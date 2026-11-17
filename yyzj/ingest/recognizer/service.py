# -*- coding: utf-8 -*-
"""切刀识别内核：把 1 分钟压力数据转成候选逐刀事件。

本模块只保留识别算法本身，由 `yyzj.ingest.opcua.loop` 调用；
配置、CLI、文件监听等运行入口在 main 项目中，不依赖任何外部目录。
"""
import json
import logging
import os
from pathlib import Path
import numpy as np
import pandas as pd
from joblib import load
from scipy.stats import spearmanr
from .pressure_features import features
from .spatial_features import add_features
from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_MIN_WARMUP_BINS,
                                           RECOGNIZER_WARMUP_BINS)

BAD = {'异常','是','true','1','断网','未采集','网络中断','离线','缺采','通信中断'}
COLUMNS = ['采集时间','轮次','支架编号','左前立柱压力','右前立柱压力','异常']

log = logging.getLogger("yyzj.recognizer")

# 预热属于算法参数，不是工作面数据：默认 36 个判断周期点；
# 特征最多回看 24 个点，因此技术下限为 25。只保留 --warmup 作为调试覆盖。
WARMUP_BINS = RECOGNIZER_WARMUP_BINS
MIN_WARMUP_BINS = RECOGNIZER_MIN_WARMUP_BINS
BINS_WINDOW = RECOGNIZER_BINS_WINDOW

def clean_value(v, pmin=0.0, pmax=85.0):
    try:
        value = float(v)
        return value if np.isfinite(value) and pmin < value < pmax else None
    except (ValueError, TypeError):
        return None


def nanarr(values):
    return np.asarray([np.nan if v is None else v for v in values], dtype=float)


def time_fmt(s):
    return pd.Timestamp(s).strftime('%Y-%m-%d %H:%M:%S')


class CutService:
    def __init__(self, model_file, state_file, supports=221, advance=0.865,
                 warmup=WARMUP_BINS, seed_direction=0, *, start_cut=1, base_distance=0.0,
                 decision_minutes=5, maintenance_start_hour=8, maintenance_end_hour=16,
                 maintenance_enabled=True, bins_window=BINS_WINDOW,
                 anomaly_values=None, pressure_min=0.0, pressure_max=85.0, fill_value=30.0,
                 threshold=None, min_gap_bins=None, valid_ratio_min=None):
        self.model = load(model_file)
        self.state_file = Path(state_file)
        self.n = int(supports)
        self.advance = float(advance)
        self.start_cut = int(start_cut)
        # 第 start_cut 刀之前的累计推进距离；第 start_cut 刀距离 = base + advance
        self.base_distance = float(base_distance)
        self.decision_minutes = int(decision_minutes)
        self.maintenance_start_hour = int(maintenance_start_hour)
        self.maintenance_end_hour = int(maintenance_end_hour)
        # OPC 面由采集循环统一负责检修暂停；这里默认保留旧行为，便于直接调用/测试。
        self.maintenance_enabled = bool(maintenance_enabled)
        self.bad = {str(x).strip().lower() for x in (BAD if anomaly_values is None else anomaly_values)}
        self.warmup = max(int(warmup), MIN_WARMUP_BINS)
        self.bins_window = max(int(bins_window), 1)
        # 预处理口径：必须与模型训练时一致
        self.pressure_min = float(pressure_min)
        self.pressure_max = float(pressure_max)
        self.fill_value = float(fill_value)
        # 判定口径：配置留空时沿用模型文件内置值；覆盖时打印一行，便于现场核对
        for name, value in (('threshold', threshold), ('min_gap_bins', min_gap_bins),
                            ('valid_ratio_min', valid_ratio_min)):
            if value is not None and float(value) != float(self.model[name]):
                print(f'注意：{name} 使用配置值 {value}（模型内置 {self.model[name]}）')
        self.threshold = float(threshold if threshold is not None else self.model['threshold'])
        self.min_gap_bins = int(min_gap_bins if min_gap_bins is not None else self.model['min_gap_bins'])
        self.valid_ratio_min = float(valid_ratio_min if valid_ratio_min is not None
                                     else self.model['valid_ratio_min'])
        # 可选旁路契约：新模型包在 joblib 同目录放 <stem>.meta.json；旧模型没有则跳过。
        self.model_contract = self._load_model_contract(Path(model_file))
        self._validate_model_contract()

        if self.state_file.exists():
            self.st = json.loads(self.state_file.read_text(encoding='utf-8'))
            # 兼容旧版 state：旧版没有这些键，补齐后再做一致性检查
            for key, default in dict(start_cut=1, base_distance_m=0.0, decision_minutes=5,
                                     maintenance_start_hour=8, maintenance_end_hour=16,
                                     pressure_min=0.0, pressure_max=85.0, fill_value=30.0,
                                     warmup_bins=self.warmup, bins_window=self.bins_window,
                                     maintenance_gap=False, maintenance_paused_at=None).items():
                self.st.setdefault(key, default)
            if self.st['supports'] != self.n or float(self.st['advance']) != self.advance:
                raise ValueError('已有 state 文件的支架数量或单刀推进距离不同，禁止混用')
            if int(self.st['decision_minutes']) != self.decision_minutes:
                raise ValueError('已有 state 文件的判断周期（decision_minutes）不同，禁止混用')
            if int(self.st.get('warmup_bins', self.warmup)) != self.warmup:
                raise ValueError('已有 state 文件的预热周期（warmup_bins）不同，禁止混用')
            if int(self.st.get('bins_window', self.bins_window)) != self.bins_window:
                raise ValueError('已有 state 文件的快照窗口（bins_window）不同，禁止混用')
            if (float(self.st['pressure_min']) != self.pressure_min or
                    float(self.st['pressure_max']) != self.pressure_max or
                    float(self.st['fill_value']) != self.fill_value):
                raise ValueError('已有 state 文件的压力有效范围/补齐值不同，禁止混用；'
                                 '这属于模型预处理口径，换口径需重新训练并换 state')
            if self.st['events']:
                if int(self.st['start_cut']) != self.start_cut or \
                        float(self.st['base_distance_m']) != self.base_distance:
                    raise ValueError('已有 state 文件已产生候选刀，起始刀号/起始距离不能修改；'
                                     '如需换工作面，请使用新的 state 文件')
            else:
                # 还没有输出刀次时允许修改起始偏移
                self.st['start_cut'] = self.start_cut
                self.st['base_distance_m'] = self.base_distance
            # 检修窗口是现场制度，可以随配置更新
            self.st['maintenance_start_hour'] = self.maintenance_start_hour
            self.st['maintenance_end_hour'] = self.maintenance_end_hour
        else:
            self.st = dict(supports=self.n, advance=self.advance, pending=None,
                           minute_history=[], bins=[], events=[], decisions=[],
                           last_minute=None, active=False, quiet=0, active_peak=0.0,
                           last_event=None, direction=int(seed_direction),
                           paused_for_maintenance=False,
                           maintenance_gap=False, maintenance_paused_at=None,
                           start_cut=self.start_cut, base_distance_m=self.base_distance,
                           decision_minutes=self.decision_minutes,
                           warmup_bins=self.warmup, bins_window=self.bins_window,
                           maintenance_start_hour=self.maintenance_start_hour,
                           maintenance_end_hour=self.maintenance_end_hour,
                           pressure_min=self.pressure_min, pressure_max=self.pressure_max,
                           fill_value=self.fill_value)
        # 已写入数据库/已消费过的候选刀不再重复交付给主服务
        self._delivered = len(self.st.get("events") or [])
        # 下一刀编号/距离：旧 state 没有这两个键时按事件序列推导；
        # 操作员锚点写入后会覆盖它们，重启仍然生效。
        self._sync_next_counters()

    def _sync_next_counters(self, *, force: bool = False) -> None:
        """保证 state 里有下一刀编号/距离；force=True 时按事件末尾重算。"""
        events = self.st.get("events") or []
        last = events[-1] if events else None
        if not force and self.st.get("next_cut_no") is not None \
                and self.st.get("next_distance_m") is not None:
            # 旧 state 可能缺/落后：只接受严格大于最后一条事件的编号
            try:
                if last is None or int(self.st["next_cut_no"]) > int(last.get("相对刀数")):
                    return
            except (TypeError, ValueError):
                pass
        if last is not None:
            try:
                nxt = int(last.get("相对刀数")) + 1
                dist = float(last.get("推进距离_m")) + self.advance
            except (TypeError, ValueError):
                nxt, dist = self.start_cut, self.base_distance + self.advance
        else:
            nxt, dist = self.start_cut, self.base_distance + self.advance
        self.st["next_cut_no"] = int(nxt)
        self.st["next_distance_m"] = round(float(dist), 4)

    def numbering_snapshot(self) -> dict:
        """给接口/日志用的编号概况；不包含压力数组。"""
        self._sync_next_counters()
        events = self.st.get("events") or []
        last = events[-1] if events else None
        return {
            "next_cut_no": int(self.st["next_cut_no"]),
            "next_distance_m": float(self.st["next_distance_m"]),
            "events": len(events),
            "last_event_cut": None if last is None else int(last.get("相对刀数")),
            "last_event_time": None if last is None else last.get("进刀时间"),
        }

    def set_anchor(self, next_cut_no, next_distance_m) -> dict:
        """操作员锚点：只改“下一刀”，历史事件不动。"""
        nxt = max(1, int(next_cut_no))
        self.st["next_cut_no"] = nxt
        self.st["next_distance_m"] = round(float(next_distance_m), 4)
        self.save()
        return self.numbering_snapshot()

    def renumber_window(self, from_cut_no, delta) -> int:
        """burn-in 回溯：把 >= from_cut_no 的事件整体平移；返回改动条数。"""
        from_cut_no, delta = int(from_cut_no), int(delta)
        if delta == 0:
            return 0
        changed = 0
        for ev in self.st.get("events") or []:
            try:
                n = int(ev.get("相对刀数"))
            except (TypeError, ValueError):
                continue
            if n < from_cut_no:
                continue
            ev["相对刀数"] = n + delta
            dist = ev.get("推进距离_m")
            if dist is not None:
                ev["推进距离_m"] = round(float(dist) + delta * self.advance, 4)
            changed += 1
        if changed:
            self._sync_next_counters(force=True)
            self.save()
        return changed

    def drop_event(self, cut_no) -> bool:
        """误检删除：把该候选从 state 的 events 里移除，后续编号接着排。"""
        cut_no = int(cut_no)
        events = self.st.get("events") or []
        kept = []
        removed = False
        for ev in events:
            try:
                same = int(ev.get("相对刀数")) == cut_no
            except (TypeError, ValueError):
                same = False
            if same and not removed:
                removed = True
                continue
            kept.append(ev)
        if not removed:
            return False
        self.st["events"] = kept
        self._delivered = min(self._delivered, len(kept))
        self._sync_next_counters(force=True)
        self.save()
        return True

    @staticmethod
    def _load_model_contract(model_file: Path) -> dict:
        """读取 joblib 同目录的可选 <stem>.meta.json；不存在时返回空字典。"""
        path = model_file.with_name(model_file.stem + ".meta.json")
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _validate_model_contract(self):
        """模型训练时的判断周期/压力口径必须与当前配置一致。

        `decision_minutes`/压力范围/补齐值会改变特征分布，硬拒绝；
        `warmup_bins`/`bins_window` 只影响可用历史长度与起判时间，记录告警即可。
        """
        if not self.model_contract:
            return
        hard = {
            "decision_minutes": int(self.decision_minutes),
            "pressure_min": float(self.pressure_min),
            "pressure_max": float(self.pressure_max),
            "fill_value": float(self.fill_value),
        }
        for key, current in hard.items():
            if key not in self.model_contract:
                continue
            try:
                trained = int(self.model_contract[key]) if key == "decision_minutes" \
                    else float(self.model_contract[key])
            except (TypeError, ValueError):
                raise ValueError(f"切刀模型契约 {key} 非法：{self.model_contract[key]!r}")
            if abs(trained - current) > 1e-9:
                raise ValueError(
                    f"切刀模型按 {key}={trained} 训练，当前配置为 {current}；"
                    "这属于模型预处理口径，请换用匹配的模型或重新训练")
        soft = {
            "warmup_bins": int(self.warmup),
            "bins_window": int(self.bins_window),
        }
        for key, current in soft.items():
            if key not in self.model_contract:
                continue
            try:
                trained = int(self.model_contract[key])
            except (TypeError, ValueError):
                log.warning("切刀模型契约 %s 非法：%r，按当前配置 %s 继续",
                            key, self.model_contract[key], current)
                continue
            if trained != current:
                log.warning("切刀模型按 %s=%s 录制，当前配置为 %s；按当前配置继续",
                            key, trained, current)

    def take_new_events(self) -> list[dict]:
        """返回上次消费之后新增的候选刀事件。"""
        events = self.st.get("events") or []
        out = events[self._delivered:]
        self._delivered = len(events)
        return list(out)

    def replayable_events(self, existing_cut_nos: set[int]) -> list[dict]:
        """返回“已写入 state、但数据库里还没有”的候选刀。

        启动时用于补偿“事件落盘后、ingest_cut 写库前进程崩溃”的窗口。
        已标记 delivered 的事件不再重放，避免人工删除的旧刀被复活。
        """
        out = []
        for event in self.st.get("events") or []:
            if event.get("delivered"):
                continue
            try:
                cut_no = int(event.get("相对刀数"))
            except (TypeError, ValueError):
                continue
            if cut_no not in existing_cut_nos:
                out.append(event)
        return out

    def mark_existing_delivered(self, existing_cut_nos: set[int]) -> int:
        """把 DB 里已存在的历史事件标记为 delivered，避免 DB 重置后旧刀复活。"""
        changed = 0
        for event in self.st.get("events") or []:
            if event.get("delivered"):
                continue
            try:
                cut_no = int(event.get("相对刀数"))
            except (TypeError, ValueError):
                continue
            if cut_no in existing_cut_nos:
                event["delivered"] = True
                changed += 1
        if changed:
            self.save()
        return changed

    def mark_event_delivered(self, cut_no: int) -> bool:
        """把候选刀标记为已交付（已写库或已确认无需写库），并落盘。"""
        changed = False
        for event in self.st.get("events") or []:
            try:
                same = int(event.get("相对刀数")) == int(cut_no)
            except (TypeError, ValueError):
                same = False
            if same and not event.get("delivered"):
                event["delivered"] = True
                changed = True
        if changed:
            self.save()
        return changed

    def save(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_file.with_suffix(self.state_file.suffix + '.tmp')
        temp.write_text(json.dumps(self.st, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        os.replace(temp, self.state_file)

    def pause_for_maintenance(self):
        """进入检修：丢弃未完成分钟，复位活动锁，标记时间轴缺口。

        由 OPC 采集循环调用；识别内核自身的检修门控在 OPC 面关闭。
        """
        self.st['pending'] = None
        self.st['active'] = False
        self.st['quiet'] = 0
        self.st['active_peak'] = 0.0
        self.st['maintenance_gap'] = True
        self.st['maintenance_paused_at'] = self.st.get('last_minute')
        self.save()

    def resume_after_maintenance(self):
        """离开检修：保留 bins 作为热启动，只清掉方向证据和活动锁。

        不能在这里清空 bins：warmup 需要 36 个判断周期（默认 3 小时），
        清空会导致检修结束后长时间不出刀。
        """
        self.st['pending'] = None
        self.st['minute_history'] = []
        self.st['active'] = False
        self.st['quiet'] = 0
        self.st['active_peak'] = 0.0
        self.st['maintenance_gap'] = True
        self.save()

    def _minute_record(self, frame):
        # 某一采样分钟的所有支架，在同一时刻读取；没有的留空，不能跨分钟补成实测值
        arrl = [None]*self.n
        arrr = [None]*self.n
        seen = set()
        for row in frame.itertuples(index=False):
            sid = int(row.支架编号)
            if sid < 1 or sid > self.n:
                continue
            seen.add(sid)
            bad = str(row.异常).strip().lower() in self.bad if pd.notna(row.异常) else False
            if not bad:
                arrl[sid-1] = clean_value(row.左前立柱压力, self.pressure_min, self.pressure_max)
                arrr[sid-1] = clean_value(row.右前立柱压力, self.pressure_min, self.pressure_max)
        source_time = None
        if '源时间' in frame.columns:
            stamps = [str(x).strip() for x in frame['源时间'].tolist()
                      if pd.notna(x) and str(x).strip()]
            if stamps:
                source_time = max(stamps)
        return dict(t=time_fmt(frame.iloc[0]['采集时间']), l=arrl, r=arrr,
                    received_supports=len(seen), source_time=source_time)

    def ingest(self, frame, flush=False):
        df = frame.copy()
        missing = [c for c in COLUMNS if c not in df]
        if missing: raise ValueError(f'缺少输入字段: {missing}')
        df['采集时间'] = pd.to_datetime(df['采集时间'],errors='coerce')
        df['支架编号'] = pd.to_numeric(df['支架编号'],errors='coerce')
        df = df.dropna(subset=['采集时间','支架编号'])
        if df.empty:
            return
        # minute-level grouped timestamps; seconds discarded (as a time-binning rule)
        df['采集时间'] = df['采集时间'].dt.floor('min')
        df = df.sort_values(['采集时间','支架编号']).drop_duplicates(['采集时间','支架编号'],keep='last')
        pending = self.st['pending']
        for moment, group in df.groupby('采集时间',sort=True):
            tm = time_fmt(moment)
            if self.st['last_minute'] and tm <= self.st['last_minute']:
                continue
            if pending is not None and tm < pending['t']:
                raise ValueError('收到晚于已处理时间但早于未完成采样分钟的数据，请按顺序分批导入')
            if pending is not None and tm > pending['t']:
                self._finish_minute(pending)
                pending = None
            record = self._minute_record(group)
            if pending is not None and tm == pending['t']:
                # 允许同一分钟分多批支架到达；非空新压力覆盖对应值
                for key in ('l','r'):
                    for j, val in enumerate(record[key]):
                        if val is not None:
                            pending[key][j] = val
                pending['received_supports'] = max(pending['received_supports'], record['received_supports'])
            else:
                pending = record
            # 支架数量齐全时立即处理，允许5分钟判断即刻发生
            if len(group) >= self.n or (pending and pending['received_supports'] >= self.n):
                self._finish_minute(pending)
                pending = None
        self.st['pending'] = pending
        if flush and pending:
            self._finish_minute(pending)
            self.st['pending'] = None
        self.save()

    def _finish_minute(self, rec):
        if self.st['last_minute'] and rec['t'] <= self.st['last_minute']:
            return
        self.st['last_minute'] = rec['t']
        hist = self.st['minute_history']
        hist.append(rec)
        del hist[:-125]  # 125个1分钟点保留方向与审计用
        stamp = pd.Timestamp(rec['t'])
        if stamp.minute % self.decision_minutes == 0:
            # 缺失的整判断周期窗口必须保持时间轴，否则历史窗口跨度会被压缩。
            # 检修恢复后的第一个判断周期例外：不补整段空窗，否则 8 小时停采会把
            # 最后 80 个 bin 全部冲成空值，恢复后的第一刀特征严重失真。
            step = self.decision_minutes
            bins=self.st['bins']
            if self.st.get('maintenance_gap'):
                self.st['maintenance_gap'] = False
            elif bins:
                last=pd.Timestamp(bins[-1]['t'])
                for missing_t in pd.date_range(last + pd.Timedelta(minutes=step),
                                               stamp - pd.Timedelta(minutes=step),
                                               freq=f'{step}min'):
                    blank=dict(t=time_fmt(missing_t),l=[None]*self.n,r=[None]*self.n,
                               received_supports=0,source_time=None)
                    bins.append(blank)
            # 每个判断周期取同步时刻压力快照，不使用窗口平均改变模型输入分布
            self.st['bins'].append(rec)
            del self.st['bins'][:-self.bins_window]
            self._decision(rec)

    def _direction(self):
        m = self.st['minute_history']
        if len(m) < 12:
            return 0,0.0,0,0.0
        # 过去60分钟：22个连续空间分区，1分钟降压活动
        m = m[-61:]
        p = np.array([nanarr(x['l']) for x in m],dtype=float)
        if len(p)<12:
            return 0,0.0,0,0.0
        d = np.diff(p,axis=0)
        valid = np.isfinite(p[1:]) & np.isfinite(p[:-1])
        unload = valid & (d <= -2.5)
        Z=22
        marks=[]
        for z in range(Z):
            lo=z*self.n//Z;hi=(z+1)*self.n//Z
            den=valid[:,lo:hi].sum(axis=1)
            frac=unload[:,lo:hi].sum(axis=1)/np.maximum(den,1)
            frac=np.where(den>=max(3,(hi-lo)//2),frac,0)
            if frac.max()>=.15:
                marks.append((z,int(frac.argmax())))
        if len(marks)<7:
            return 0,0.0,len(marks),0.0
        x,y=np.asarray(marks).T
        if len(np.unique(y))<=1:
            return 0,0.0,len(marks),0.0
        rho=float(spearmanr(x,y).statistic)
        if not np.isfinite(rho):rho=0.
        span=float(np.percentile(y,85)-np.percentile(y,15))
        conf=abs(rho)*min(span/10.,1.)*min(len(marks)/12.,1.)
        return (1 if rho>0 else -1),round(conf,4),len(marks),round(rho,4)

    def _spatial_evidence(self, sign):
        """最近60分钟各区是否出现有效卸载；前70%按割煤方向排序。
        仅作为辅助审计，阈值未经1分钟现场数据标定，不用于强制证明整刀。
        """
        hist=self.st['minute_history'][-61:]
        if len(hist)<2:
            return 0.0,0.0
        p=np.array([nanarr(r['l']) for r in hist],dtype=float)
        valid=np.isfinite(p[1:])&np.isfinite(p[:-1])
        act=valid&(np.diff(p,axis=0)<=-2.5)
        Z=22
        hit=[]
        for z in range(Z):
            lo=z*self.n//Z;hi=(z+1)*self.n//Z
            den=valid[:,lo:hi].sum(axis=1)
            frac=act[:,lo:hi].sum(axis=1)/np.maximum(den,1)
            hit.append(bool(np.any((den>=max(3,(hi-lo)//2))&(frac>=.15))))
        arr=np.asarray(hit,dtype=float)
        if sign<0:
            arr=arr[::-1]
        front=int(round(Z*.70))
        return round(float(arr[:front].mean()),3),round(float(arr[front:].mean()),3)

    def _in_maintenance(self, tm):
        if not self.maintenance_enabled:
            return False
        start, end = self.maintenance_start_hour, self.maintenance_end_hour
        if start == end:
            return False
        if start < end:
            return start <= tm.hour < end
        # 跨零点，例如 22:00–06:00
        return tm.hour >= start or tm.hour < end

    def _decision(self, rec):
        tm=pd.Timestamp(rec['t'])
        maintenance=self._in_maintenance(tm)
        bs=self.st['bins']
        # 预热只统计“有有效压力”的窗口：断采补出来的空 bin 不能冒充历史证据，
        # 否则断采后第一次判断就会用几乎全填充值的窗口打分（见设计定稿 Q6）。
        effective = sum(1 for b in bs if any(v is not None for v in (b.get('l') or [])))
        if effective < self.warmup:
            self.st['decisions'].append(dict(
                判断时间=rec['t'], 活动概率=None,
                状态=f'历史窗口预热中（有效 {effective}/{self.warmup}）',
                候选累计刀数=len(self.st['events'])))
            return
        p=np.asarray([nanarr(x['l']) for x in bs],dtype=np.float32)
        x0,nm=features(p, self.pressure_min, self.pressure_max, self.fill_value)
        if len(nm)==len(self.model['feature_names']):
            X=x0;names=nm
        else:
            ext,n2,_=add_features(p, self.pressure_min, self.pressure_max, self.fill_value)
            X=np.column_stack([x0,ext]);names=nm+n2
        if names != self.model['feature_names']:
            raise ValueError('模型特征不一致，须使用同包的模型及特征代码')
        score=float(self.model['classifier'].predict_proba(X[-1:])[:,1][0])
        quality=float(np.mean(np.isfinite(p[-1]) & (p[-1]>self.pressure_min) & (p[-1]<self.pressure_max)))
        direction,confidence,zones,rho=self._direction()
        expected = -int(self.st['direction']) if self.st['direction'] else 0
        chosen = direction if confidence >= .5 else expected
        front_cov,rear_cov=self._spatial_evidence(chosen)
        thr=self.threshold
        if maintenance:
            # 保留进行中状态，检修期间禁止新增事件，也不根据静默清空活动
            self.st['paused_for_maintenance']=self.st['active']
            status='检修暂停' if self.st['active'] else '检修中'
        elif quality < self.valid_ratio_min:
            status='数据有效率不足，暂停计刀'
        else:
            self.st['paused_for_maintenance']=False
            if self.st['active']:
                if score < thr*.6:
                    self.st['quiet']+=1
                else:
                    self.st['quiet']=0
                self.st['active_peak']=max(self.st['active_peak'],score)
                # 至少连续两个5分钟静默才解除刀次锁
                if self.st['quiet']>=2:
                    self.st['active']=False
                    self.st['quiet']=0
                    status='活动结束，等待新活动'
                else:
                    status='同一候选刀活动中（不重复计刀）'
            else:
                gap=self.min_gap_bins*self.decision_minutes
                last=pd.Timestamp(self.st['last_event']) if self.st['last_event'] else None
                gap_ok=last is None or (tm-last).total_seconds()/60>=gap
                if score>=thr and gap_ok:
                    self.st['active']=True
                    self.st['active_peak']=score
                    self.st['quiet']=0
                    prevdir=int(self.st['direction'])
                    # W型方向约束仅用于辅助复核，不直接拒绝候选事件
                    note=''
                    if direction and confidence>=.50:
                        if prevdir and direction==prevdir: note='压力方向与W型预计方向冲突，需复核'
                        self.st['direction']=direction
                    elif prevdir:
                        note='方向证据不足，按W型规律预计下一刀反向，未经证实'
                        self.st['direction']=-prevdir
                    else:note='方向未知，需现场初始化'
                    if front_cov<.25:
                        note += ';前70%卸载覆盖较低，候选需重点复核'
                    seq=len(self.st['events'])+1
                    n=int(self.st.get('next_cut_no') or self.start_cut)
                    distance=round(float(self.st.get('next_distance_m')
                                         or (self.base_distance + self.advance)), 4)
                    ev=dict(相对刀数=n, 推进距离_m=distance,进刀时间=rec['t'],
                            压力采样时间=rec['t'],源时间=rec.get('source_time'),
                            活动评分=round(score,5),
                            传播方向=f'1#→{self.n}#' if self.st['direction']==1 else (f'{self.n}#→1#' if self.st['direction']==-1 else '不确定'),
                            方向置信度=confidence,有效响应分区数=zones,方向Spearman=rho,
                            前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,
                            复核说明=note,状态='算法候选，非现场确认完整刀',
                            left=rec['l'],right=rec['r'],
                            delivered=False)
                    self.st['events'].append(ev)
                    self.st['next_cut_no'] = n + 1
                    self.st['next_distance_m'] = round(distance + self.advance, 4)
                    self.st['last_event']=rec['t']
                    status='触发新候选刀次 +1'
                else:
                    status='未满足新的候选进刀触发条件'
        self.st['decisions'].append(dict(判断时间=rec['t'],活动概率=round(score,5),
                                        有效支架比例=round(quality,3),
                                        方向置信度=confidence,前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,状态=status,
                                        候选累计刀数=len(self.st['events'])))
