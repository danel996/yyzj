# -*- coding: utf-8 -*-
"""切刀跟踪器 CutTracker：平台层统一的刀号编号与识别状态。

识别器插件（顶层 recognizers/<id>/）只负责“判刀”：继承本类并覆盖 ``_decision``（按判断周期）
或 ``ingest``（逐帧）。刀号/距离编号、操作员锚点、重新编号、误检删除、投递与重放状态、
检修暂停、state 文件读写都在这里，与判刀方式无关；替换识别器时不会弄乱编号。
"""
import json
import logging
import os
from pathlib import Path
import numpy as np
import pandas as pd
from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_MIN_WARMUP_BINS,
                                           RECOGNIZER_WARMUP_BINS)

log = logging.getLogger("yyzj.recognizer")

BAD = {'异常','是','true','1','断网','未采集','网络中断','离线','缺采','通信中断'}
COLUMNS = ['采集时间','轮次','支架编号','左前立柱压力','右前立柱压力','异常']

# 预热属于算法参数，不是工作面数据：默认 36 个判断周期点；
# 特征最多回看 24 个点，因此技术下限为 25。只保留 --warmup 作为调试覆盖。
WARMUP_BINS = RECOGNIZER_WARMUP_BINS
MIN_WARMUP_BINS = RECOGNIZER_MIN_WARMUP_BINS
BINS_WINDOW = RECOGNIZER_BINS_WINDOW

# state 只保留近期记录：已交付的候选刀与判断记录只增不减时，6 个月会长到数十 MB，
# 而 state 每个采集周期都整份重写。未交付的候选刀（重放要用）永远保留。
KEEP_DELIVERED_EVENTS = 50
KEEP_DECISIONS = 2000          # 5 分钟一个判断周期时约 7 天
MAX_BLANK_MINUTES = 7 * 24 * 60  # 判断周期间隔超过该值视为时钟跳变/长时间中断，报错而不是补空 bin


def write_state(path, st: dict) -> None:
    """原子写 state：写临时文件后用 os.replace 换上。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    data = json.dumps(st, ensure_ascii=False, allow_nan=False).encode('utf-8')
    temp.write_bytes(data)
    os.replace(temp, path)


def load_state(path) -> dict | None:
    """读 state；文件不存在返回 None，损坏时抛错（不静默当作新 state，否则刀号会从头编起）。"""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        st = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(st, dict):
            raise ValueError('内容不是 JSON 对象')
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(
            f'识别 state 损坏，请在工作面页面重置识别 state：{path}（{exc}）') from exc
    return st


def compact_state(st: dict, delivered_upto: int) -> int:
    """裁剪 state 里的历史记录，返回从 events 头部删掉的条数（调用方据此平移交付游标）。

    只删 delivered_upto 之前、且已交付的事件；最后一条事件始终保留（编号推导要用）。
    """
    decisions = st.get('decisions')
    if isinstance(decisions, list) and len(decisions) > KEEP_DECISIONS:
        del decisions[:len(decisions) - KEEP_DECISIONS]
    events = st.get('events')
    if not isinstance(events, list):
        return 0
    delivered = [i for i, ev in enumerate(events[:delivered_upto]) if ev.get('delivered')]
    excess = len(delivered) - KEEP_DELIVERED_EVENTS
    if excess <= 0:
        return 0
    drop = set(delivered[:excess])
    drop.discard(len(events) - 1)
    if not drop:
        return 0
    st['events'] = [ev for i, ev in enumerate(events) if i not in drop]
    st['events_trimmed'] = int(st.get('events_trimmed') or 0) + len(drop)
    return len(drop)

def clean_value(v, pmin=0.0, pmax=85.0):
    try:
        value = float(v)
        return value if np.isfinite(value) and pmin < value < pmax else None
    except (ValueError, TypeError):
        return None


def nanarr(values):
    return np.asarray([np.nan if v is None else v for v in values], dtype=float)


def rebase_state(st: dict, start_cut, base_distance_m, advance) -> None:
    """就地把 state 改到新起点：清空候选刀，下一刀 = 起始刀号/起始距离 + 一刀。

    只用于历史导入前（库里还没有刀）：此时的候选刀从未入库，按旧起点编号会和历史撞号。
    """
    st['events'] = []
    st['start_cut'] = int(start_cut)
    st['base_distance_m'] = float(base_distance_m)
    st['next_cut_no'] = int(start_cut)
    st['next_distance_m'] = round(float(base_distance_m) + float(advance), 4)


def rebase_state_file(path, start_cut, base_distance_m) -> bool:
    """识别器未加载时直接改 state 文件；没有文件返回 False。"""
    path = Path(path)
    if not path.is_file():
        return False
    st = load_state(path)
    if st is None:
        return False
    rebase_state(st, start_cut, base_distance_m, float(st.get('advance') or 0.0))
    write_state(path, st)
    return True


def time_fmt(s):
    return pd.Timestamp(s).strftime('%Y-%m-%d %H:%M:%S')


class CutTracker:
    # 识别靠“有效判断周期窗口”的插件（需要预热）把它设为 True；逐刀快照这类不需要预热
    uses_warmup = False

    def __init__(self, state_file, supports=221, advance=0.865,
                 warmup=WARMUP_BINS, seed_direction=0, *, start_cut=1, base_distance=0.0,
                 decision_minutes=5, maintenance_start_hour=8, maintenance_end_hour=16,
                 maintenance_enabled=True, bins_window=BINS_WINDOW,
                 anomaly_values=None, pressure_min=0.0, pressure_max=85.0, fill_value=30.0):
        self.state_file = Path(state_file)
        # OPC 采集循环统一判定检修（含手动“恢复计刀”）后写入；None 表示按自身配置判断。
        # 否则手动恢复只改了采集循环的状态，识别器仍按检修时段停止计刀，界面显示已恢复却漏刀。
        self.external_gate = None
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
        loaded = load_state(self.state_file)
        if loaded is not None:
            self.st = loaded
            # 兼容旧版 state：旧版没有这些键，补齐后再做一致性检查
            for key, default in dict(start_cut=1, base_distance_m=0.0, decision_minutes=5,
                                     maintenance_start_hour=8, maintenance_end_hour=16,
                                     pressure_min=0.0, pressure_max=85.0, fill_value=30.0,
                                     warmup_bins=self.warmup, bins_window=self.bins_window,
                                     maintenance_gap=False, maintenance_paused_at=None,
                                     decision_error=None, decision_error_at=None).items():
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

    def warmup_status(self) -> dict | None:
        """预热进度：不需要预热的识别器返回 None。

        断线/停机超过窗口长度后有效判断周期清零，要重新攒够 warmup 个才恢复判刀，
        期间不会出刀；返回 need_minutes 供告警估算“还要多久”。
        """
        if not self.uses_warmup:
            return None
        effective = sum(1 for b in (self.st.get('bins') or [])
                        if any(v is not None for v in (b.get('l') or [])))
        return {"effective": effective, "warmup": int(self.warmup),
                "ready": effective >= self.warmup,
                "need_minutes": max(0, self.warmup - effective) * self.decision_minutes}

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
        """操作员刀号标定：只改“下一刀”，历史事件不动。"""
        nxt = max(1, int(next_cut_no))
        self.st["next_cut_no"] = nxt
        self.st["next_distance_m"] = round(float(next_distance_m), 4)
        self.save()
        return self.numbering_snapshot()

    def rebase(self, start_cut, base_distance_m) -> None:
        """历史导入前改起始刀号/距离：丢弃已有候选刀（它们从未入库），按新起点重排编号。"""
        self.start_cut = int(start_cut)
        self.base_distance = float(base_distance_m)
        rebase_state(self.st, self.start_cut, self.base_distance, self.advance)
        self._delivered = 0
        self.save()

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

    def _decision(self, rec):
        """按判断周期判刀；由识别器子类实现。rec 为该周期的同步快照（t/l/r/...）。"""
        raise NotImplementedError("识别器必须实现 _decision，或覆盖 ingest 自行判刀")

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

    def discard_event(self, cut_no: int) -> bool:
        """撤销一条尚未写库的候选刀：从事件里删除，并把“下一刀”编号/距离退回它。

        用于数据源核对失败（mock 进度与面刀号不一致）时丢弃这一刀而不占用刀号；
        逐刀快照识别器的 snapshot_last 保持为这一帧，同一帧不会被再次计刀。
        """
        events = self.st.get("events") or []
        for i in range(len(events) - 1, -1, -1):
            event = events[i]
            try:
                same = int(event.get("相对刀数")) == int(cut_no)
            except (TypeError, ValueError):
                same = False
            if not same or event.get("delivered"):
                continue
            events.pop(i)
            self._delivered = min(self._delivered, len(events))
            self.st["next_cut_no"] = int(cut_no)
            try:
                self.st["next_distance_m"] = round(float(event.get("推进距离_m")), 4)
            except (TypeError, ValueError):
                pass
            self.save()
            return True
        return False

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

    def event_count(self) -> int:
        """累计候选刀数（含已从 state 裁剪掉的早期事件）；只用于展示。"""
        return len(self.st.get('events') or []) + int(self.st.get('events_trimmed') or 0)

    def save(self):
        delivered = getattr(self, "_delivered", None)
        if delivered is not None:
            removed = compact_state(self.st, delivered)
            if removed:
                self._delivered = max(0, delivered - removed)
        write_state(self.state_file, self.st)

    def pause_for_maintenance(self):
        """进入检修：丢弃未完成分钟，复位活动锁，标记时间轴缺口。

        由 OPC 采集循环调用；识别内核自身的检修门控在 OPC 面关闭。
        """
        self.st['pending'] = None
        self.st['active'] = False
        self.st['quiet'] = 0
        self.st['active_peak'] = 0.0
        self.st['maintenance_gap'] = True
        self.st["maintenance_gap_after"] = None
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
        self.st["maintenance_gap_after"] = None
        self.save()

    def mark_reconnect_gap(self):
        """OPC 断线重连：标记时间轴缺口，下一个判断周期跳过补空 bin。

        与 resume_after_maintenance 不同，不清 minute_history/活动锁——网络瞬断不该重置判刀状态。
        长断线重连后若不标记，_finish_minute 会按 5 分钟一格补空 bin，80 窗有效历史被挤光，
        warmup 从 36 掉到个位数，要再等 3 小时才恢复判刀。
        """
        self.st['maintenance_gap'] = True
        self.st["maintenance_gap_after"] = self.st.get("last_minute")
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
        times = pd.to_datetime(df['采集时间'], errors='coerce')
        support_ids = pd.to_numeric(df['支架编号'], errors='coerce')
        df = df.assign(采集时间=times, 支架编号=support_ids)
        df = df.dropna(subset=['采集时间','支架编号'])
        if df.empty:
            return
        # minute-level grouped timestamps; seconds discarded (as a time-binning rule)
        df = df.assign(采集时间=df['采集时间'].dt.floor('min'))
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
            gap_after = self.st.get("maintenance_gap_after")
            if self.st.get("maintenance_gap") and (
                    gap_after is None or stamp > pd.Timestamp(gap_after)):
                self.st["maintenance_gap"] = False
                self.st.pop("maintenance_gap_after", None)
            elif bins:
                last=pd.Timestamp(bins[-1]['t'])
                gap_minutes = (stamp - last).total_seconds() / 60.0
                if gap_minutes > MAX_BLANK_MINUTES:
                    raise ValueError(
                        f"识别时间从 {time_fmt(last)} 跳到 {rec['t']}（间隔 {gap_minutes:.0f} 分钟），"
                        "疑似时钟跳变或长时间中断；请核对采集时间，或在工作面页面重置识别 state")
                for missing_t in pd.date_range(last + pd.Timedelta(minutes=step),
                                               stamp - pd.Timedelta(minutes=step),
                                               freq=f'{step}min'):
                    blank=dict(t=time_fmt(missing_t),l=[None]*self.n,r=[None]*self.n,
                               received_supports=0,source_time=None)
                    bins.append(blank)
            # 每个判断周期取同步时刻压力快照，不使用窗口平均改变模型输入分布
            self.st['bins'].append(rec)
            del self.st['bins'][:-self.bins_window]
            self._decide(rec)

    def _decide(self, rec):
        """跑一次判刀；识别器自己的异常只影响本周期，不能打断编号、落盘和采集链。

        2026-11-21 现场事故：40108 插件少导入 `nanarr`，判刀每个周期都抛 NameError，
        异常一路冒到 OPC 采集循环被当成“采集失败”断开重连，14 小时一条候选刀都没出，
        界面却只显示网络类报错。这里把识别器异常兜住并落成可读状态（见
        `decision_error_status`），采集与分钟证据照常继续。
        """
        try:
            self._decision(rec)
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            if self.st.get('decision_error') == detail:
                # 同一个错误反复出现时只留一行，避免每个周期刷一份堆栈
                log.warning("识别器判刀仍然失败，本周期不计刀（采集继续）：%s", detail)
            else:
                log.exception("识别器判刀失败，本周期不计刀（采集继续）：%s", detail)
            self.st['decision_error'] = detail
            self.st['decision_error_at'] = rec.get('t')
            self.st['decisions'].append(dict(
                判断时间=rec['t'], 活动概率=None,
                状态=f'判刀异常，本周期未计刀：{detail}',
                候选累计刀数=self.event_count()))
        else:
            if self.st.get('decision_error'):
                # 恢复正常后清掉，避免界面一直挂着旧错误
                self.st['decision_error'] = None
                self.st['decision_error_at'] = None

    def decision_error_status(self) -> dict | None:
        """最近一次判刀异常（下一次判刀成功后清空）；没有异常返回 None。"""
        detail = self.st.get('decision_error')
        if not detail:
            return None
        return {"message": str(detail), "at": self.st.get('decision_error_at')}

    def _in_maintenance(self, tm):
        if self.external_gate is not None:
            return bool(self.external_gate)
        if not self.maintenance_enabled:
            return False
        start, end = self.maintenance_start_hour, self.maintenance_end_hour
        if start == end:
            return False
        if start < end:
            return start <= tm.hour < end
        # 跨零点，例如 22:00–06:00
        return tm.hour >= start or tm.hour < end

