# -*- coding: utf-8 -*-
"""液压支架进刀识别：1分钟Excel采集、按配置判断周期（默认5分钟）判断、Excel逐刀输出。

工作面参数（支架数、推进距离、起始刀号/距离、判断周期、检修窗口等）放在
conversion_config.toml，换工作面只改配置和模型，不改代码。

使用每个判断周期的同步压力快照进行候选活动评分，利用1分钟压力序列
辅助估计支架压力响应传播方向。所有候选计数均需现场校核。

运行：python realtime_cut_service.py --config conversion_config.toml --input pressure.xlsx
"""
import argparse
import copy
import json
import os
from pathlib import Path
import numpy as np
import pandas as pd
from joblib import load
from scipy.stats import spearmanr
from .pressure_features import features
from .spatial_features import add_features

try:
    import tomllib                    # Python 3.11+
except ModuleNotFoundError:           # Python 3.10 需要 tomli
    try:
        import tomli as tomllib
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError('Python 3.10 读取 TOML 需要安装 tomli：pip install tomli') from exc

BAD = {'异常','是','true','1','断网','未采集','网络中断','离线','缺采','通信中断'}
COLUMNS = ['采集时间','轮次','支架编号','左前立柱压力','右前立柱压力','异常']

# 预热属于算法参数，不是工作面数据：默认 36 个判断周期点；
# 特征最多回看 24 个点，因此技术下限为 25。只保留 --warmup 作为调试覆盖。
WARMUP_BINS = 36
MIN_WARMUP_BINS = 25

# 转换配置的内置默认值。现场应以 conversion_config.toml 为准；
# 这些默认值只用于配置文件缺失时兜底，不代表其他工作面。
DEFAULT_CONFIG = {
    'supports': 221,
    'advance_m_per_cut': 0.865,
    'start_cut': 1,
    'base_distance_m': 0.0,
    'maintenance': {'start_hour': 8, 'end_hour': 16},
    'initial_direction': 'unknown',
    'anomaly_values': sorted(BAD),
    # 模型/预处理契约：压力有效范围、缺失补齐值、判断周期必须与训练时一致；
    # 判定阈值等留空时使用 joblib 内的值，写入则覆盖。
    'model': {
        'decision_minutes': 5,
        'pressure_min': 0.0,
        'pressure_max': 85.0,
        'fill_value': 30.0,
        'threshold': None,
        'min_gap_bins': None,
        'valid_ratio_min': None,
    },
    'paths': {
        'model': 'pressure_activity_model.joblib',
        'state': '运行状态/state.json',
        'out': '识别输出',
    },
}


def _merge_config(base, override):
    """递归覆盖配置；只覆盖显式给出的键，未写的键保留默认值。"""
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge_config(base[key], value)
        else:
            base[key] = value
    return base


def load_config(path=None):
    """读取 TOML 配置。

    默认读取本程序同目录的 conversion_config.toml；显式 --config 的相对路径
    按当前工作目录解析。配置内部的 paths.* 相对路径按配置文件目录解析。
    """
    if path:
        p = Path(path)
        if not p.is_absolute():
            p = Path.cwd() / p
    else:
        p = Path(__file__).resolve().parent / 'conversion_config.toml'
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if not p.exists():
        if path:
            raise FileNotFoundError(f'配置文件不存在：{p}')
        print(f'警告：未找到 {p}，使用内置默认配置；建议复制 conversion_config.toml 后按工作面修改。')
        return cfg, p
    user = tomllib.loads(p.read_text(encoding='utf-8-sig'))
    _merge_config(cfg, user)
    # 兼容旧版顶层 decision_minutes；现在它属于模型契约，放到 [model] 段
    if 'decision_minutes' in cfg:
        cfg['model']['decision_minutes'] = cfg.pop('decision_minutes')
        print('提示：decision_minutes 已迁移到 [model] 段，请更新配置文件')
    return cfg, p


def _config_path(value, base_dir):
    """配置里的相对路径按配置文件目录解析；绝对路径原样返回。"""
    p = Path(value)
    return p if p.is_absolute() else base_dir / p


def _validate_config(cfg):
    n = int(cfg['supports'])
    if n <= 0:
        raise ValueError('supports 必须为正整数')
    if float(cfg['advance_m_per_cut']) <= 0:
        raise ValueError('advance_m_per_cut 必须大于 0')
    if int(cfg['start_cut']) < 1:
        raise ValueError('start_cut 必须 >= 1')
    if float(cfg['base_distance_m']) < 0:
        raise ValueError('base_distance_m 不能为负')
    dm = int(cfg['model']['decision_minutes'])
    if dm < 1 or 60 % dm != 0:
        raise ValueError('decision_minutes 必须是能整除 60 的正整数（如 5、10、15）')
    start_h = int(cfg['maintenance']['start_hour'])
    end_h = int(cfg['maintenance']['end_hour'])
    if not (0 <= start_h <= 24 and 0 <= end_h <= 24):
        raise ValueError('maintenance.start_hour / end_hour 必须在 0–24')
    if cfg['initial_direction'] not in ('unknown', 'forward', 'reverse'):
        raise ValueError('initial_direction 只能是 unknown / forward / reverse')
    m = cfg['model']
    pmin, pmax = float(m['pressure_min']), float(m['pressure_max'])
    if not (np.isfinite(pmin) and np.isfinite(pmax) and pmin < pmax):
        raise ValueError('model.pressure_min 必须小于 model.pressure_max')
    if not np.isfinite(float(m['fill_value'])):
        raise ValueError('model.fill_value 必须是有限数')
    thr = m.get('threshold')
    if thr is not None and not 0 <= float(thr) <= 1:
        raise ValueError('model.threshold 必须在 0–1')
    gap = m.get('min_gap_bins')
    if gap is not None and int(gap) < 0:
        raise ValueError('model.min_gap_bins 不能为负')
    vr = m.get('valid_ratio_min')
    if vr is not None and not 0 <= float(vr) <= 1:
        raise ValueError('model.valid_ratio_min 必须在 0–1')
    return cfg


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
        self.bad = {str(x).strip().lower() for x in (BAD if anomaly_values is None else anomaly_values)}
        self.warmup = max(int(warmup), MIN_WARMUP_BINS)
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

        if self.state_file.exists():
            self.st = json.loads(self.state_file.read_text(encoding='utf-8'))
            # 兼容旧版 state：旧版没有这些键，补齐后再做一致性检查
            for key, default in dict(start_cut=1, base_distance_m=0.0, decision_minutes=5,
                                     maintenance_start_hour=8, maintenance_end_hour=16,
                                     pressure_min=0.0, pressure_max=85.0, fill_value=30.0).items():
                self.st.setdefault(key, default)
            if self.st['supports'] != self.n or float(self.st['advance']) != self.advance:
                raise ValueError('已有 state 文件的支架数量或单刀推进距离不同，禁止混用')
            if int(self.st['decision_minutes']) != self.decision_minutes:
                raise ValueError('已有 state 文件的判断周期（decision_minutes）不同，禁止混用')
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
                           start_cut=self.start_cut, base_distance_m=self.base_distance,
                           decision_minutes=self.decision_minutes,
                           maintenance_start_hour=self.maintenance_start_hour,
                           maintenance_end_hour=self.maintenance_end_hour,
                           pressure_min=self.pressure_min, pressure_max=self.pressure_max,
                           fill_value=self.fill_value)
        # 已写入数据库/已消费过的候选刀不再重复交付给主服务
        self._delivered = len(self.st.get("events") or [])

    def take_new_events(self) -> list[dict]:
        """返回上次消费之后新增的候选刀事件。"""
        events = self.st.get("events") or []
        out = events[self._delivered:]
        self._delivered = len(events)
        return list(out)

    def save(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_file.with_suffix(self.state_file.suffix + '.tmp')
        temp.write_text(json.dumps(self.st, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        os.replace(temp, self.state_file)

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
        return dict(t=time_fmt(frame.iloc[0]['采集时间']), l=arrl, r=arrr,
                    received_supports=len(seen))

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
            # 缺失的整判断周期窗口必须保持时间轴，否则历史窗口跨度会被压缩
            step = self.decision_minutes
            bins=self.st['bins']
            if bins:
                last=pd.Timestamp(bins[-1]['t'])
                for missing_t in pd.date_range(last + pd.Timedelta(minutes=step),
                                               stamp - pd.Timedelta(minutes=step),
                                               freq=f'{step}min'):
                    blank=dict(t=time_fmt(missing_t),l=[None]*self.n,r=[None]*self.n,received_supports=0)
                    bins.append(blank)
            # 每个判断周期取同步时刻压力快照，不使用窗口平均改变模型输入分布
            self.st['bins'].append(rec)
            del self.st['bins'][:-80]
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
        if len(bs)<self.warmup:
            self.st['decisions'].append(dict(判断时间=rec['t'],活动概率=None,状态='历史窗口预热中',候选累计刀数=len(self.st['events'])))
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
                    n=self.start_cut+seq-1
                    distance=round(self.base_distance+seq*self.advance,4)
                    ev=dict(相对刀数=n, 推进距离_m=distance,进刀时间=rec['t'],
                            压力采样时间=rec['t'],活动评分=round(score,5),
                            传播方向=f'1#→{self.n}#' if self.st['direction']==1 else (f'{self.n}#→1#' if self.st['direction']==-1 else '不确定'),
                            方向置信度=confidence,有效响应分区数=zones,方向Spearman=rho,
                            前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,
                            复核说明=note,状态='算法候选，非现场确认完整刀',
                            left=rec['l'],right=rec['r'])
                    self.st['events'].append(ev)
                    self.st['last_event']=rec['t']
                    status='触发新候选刀次 +1'
                else:
                    status='未满足新的候选进刀触发条件'
        self.st['decisions'].append(dict(判断时间=rec['t'],活动概率=round(score,5),
                                        有效支架比例=round(quality,3),
                                        方向置信度=confidence,前70区域响应覆盖=front_cov,后30区域辅助覆盖=rear_cov,状态=status,
                                        候选累计刀数=len(self.st['events'])))

    def export(self, out):
        """导出四份Excel工作簿；两侧逐刀表共享同一刀次、距离及时间。"""
        dst = Path(out)
        dst.mkdir(parents=True, exist_ok=True)
        ev = self.st['events']
        head = ['相对刀数', '推进距离/m', '进刀时间']
        common, left, right = [], [], []
        for e in ev:
            common.append({k: v for k, v in e.items() if k not in ['left', 'right']})
            top = {
                '相对刀数': e['相对刀数'],
                '推进距离/m': e['推进距离_m'],
                '进刀时间': pd.Timestamp(e['进刀时间']),
            }
            left.append(dict(top, **{f'{k+1}#': v for k, v in enumerate(e['left'])}))
            right.append(dict(top, **{f'{k+1}#': v for k, v in enumerate(e['right'])}))
        wide = head + [f'{j}#' for j in range(1, self.n+1)]
        left_df = pd.DataFrame(left, columns=wide)
        right_df = pd.DataFrame(right, columns=wide)
        event_df = pd.DataFrame(common, columns=[
            '相对刀数', '推进距离_m', '进刀时间', '压力采样时间', '活动评分',
            '传播方向', '方向置信度', '有效响应分区数', '方向Spearman',
            '前70区域响应覆盖', '后30区域辅助覆盖', '复核说明', '状态'
        ])
        decisions_df = pd.DataFrame(self.st['decisions'], columns=[
            '判断时间', '活动概率', '状态', '候选累计刀数', '有效支架比例',
            '方向置信度', '前70区域响应覆盖', '后30区域辅助覆盖'
        ])
        for col in ['进刀时间', '压力采样时间']:
            if col in event_df.columns:
                event_df[col] = pd.to_datetime(event_df[col], errors='coerce')
        if '判断时间' in decisions_df:
            decisions_df['判断时间'] = pd.to_datetime(decisions_df['判断时间'], errors='coerce')
        files = [
            ('左前立柱_候选逐刀压力.xlsx', '左前立柱逐刀压力', left_df),
            ('右前立柱_候选逐刀压力.xlsx', '右前立柱逐刀压力', right_df),
            ('候选刀次与方向.xlsx', '候选刀次', event_df),
            ('每5分钟判断记录.xlsx', '判断记录', decisions_df),
        ]
        for filename, sheetname, df in files:
            path = dst / filename
            # 逐个文件安全替换，避免中断时破坏已有输出。
            tmp_path = dst / (path.stem + '.tmp.xlsx')
            with pd.ExcelWriter(tmp_path, engine='openpyxl',
                                datetime_format='yyyy-mm-dd hh:mm:ss') as writer:
                df.to_excel(writer, sheet_name=sheetname, index=False,
                            freeze_panes=(1, 3 if len(df.columns) > 30 else 0))
            os.replace(tmp_path, path)
        return len(ev)


def read_data(path):
    """仅接收Excel .xlsx文件，列名必须和采集接口一致。"""
    path = Path(path)
    if path.suffix.lower() != '.xlsx':
        raise ValueError(f'仅支持 .xlsx 输入文件：{path}')
    if not path.is_file():
        raise FileNotFoundError(f'输入文件不存在：{path}')
    return pd.read_excel(path, engine='openpyxl')


def main():
    ap=argparse.ArgumentParser(description='OPC/Excel 采集数据 → 标准候选逐刀表')
    ap.add_argument('--config',default=None,
                    help='TOML 配置文件；默认与本程序同目录的 conversion_config.toml')
    ap.add_argument('--input',action='append',required=True,help='可重复指定多个1分钟 .xlsx Excel文件')
    ap.add_argument('--model',default=None,help='覆盖配置 paths.model')
    ap.add_argument('--state',default=None,help='覆盖配置 paths.state；续批次必须沿用同一路径')
    ap.add_argument('--out',default=None,help='覆盖配置 paths.out')
    ap.add_argument('--supports',type=int,default=None,help='覆盖配置 supports（必须与模型训练时一致）')
    ap.add_argument('--advance',type=float,default=None,help='覆盖配置 advance_m_per_cut')
    ap.add_argument('--start-cut',type=int,default=None,help='覆盖配置 start_cut（第一条输出刀的相对刀号）')
    ap.add_argument('--base-distance',type=float,default=None,
                    help='覆盖配置 base_distance_m（第一条输出刀之前的累计推进距离）')
    ap.add_argument('--warmup',type=int,default=None,
                    help=f'高级调试参数：预热判断周期数，默认 {WARMUP_BINS}，最低 {MIN_WARMUP_BINS}；一般不需要改')
    ap.add_argument('--decision-minutes',type=int,default=None,
                    help='覆盖配置 decision_minutes（默认5；必须与模型训练周期一致）')
    ap.add_argument('--maintenance-start',type=int,default=None,help='覆盖配置 maintenance.start_hour')
    ap.add_argument('--maintenance-end',type=int,default=None,help='覆盖配置 maintenance.end_hour')
    ap.add_argument('--initial-direction',choices=['unknown','forward','reverse'],default=None,
                    help='覆盖配置 initial_direction')
    ap.add_argument('--flush',action='store_true',
                    help='强制完成最后一条不足 supports 台的分钟记录，缺失支架留空')
    args=ap.parse_args()

    cfg, cfg_path = load_config(args.config)
    # 命令行显式参数优先于配置文件；None 表示沿用配置文件
    for key, value in {
        'supports': args.supports,
        'advance_m_per_cut': args.advance,
        'start_cut': args.start_cut,
        'base_distance_m': args.base_distance,
    }.items():
        if value is not None:
            cfg[key] = value
    if args.decision_minutes is not None:
        cfg['model']['decision_minutes'] = args.decision_minutes
    if args.maintenance_start is not None:
        cfg['maintenance']['start_hour'] = args.maintenance_start
    if args.maintenance_end is not None:
        cfg['maintenance']['end_hour'] = args.maintenance_end
    if args.initial_direction is not None:
        cfg['initial_direction'] = args.initial_direction
    cfg = _validate_config(cfg)

    # 配置里的相对路径相对于配置文件目录；命令行路径相对于当前工作目录
    cfg_dir = cfg_path.parent
    model = Path(args.model) if args.model else _config_path(cfg['paths']['model'], cfg_dir)
    state = Path(args.state) if args.state else _config_path(cfg['paths']['state'], cfg_dir)
    out = Path(args.out) if args.out else _config_path(cfg['paths']['out'], cfg_dir)
    direction={'unknown':0,'forward':1,'reverse':-1}[cfg['initial_direction']]
    warmup = WARMUP_BINS if args.warmup is None else args.warmup

    mcfg = cfg['model']
    svc=CutService(
        model, state, cfg['supports'], cfg['advance_m_per_cut'],
        warmup, direction,
        start_cut=cfg['start_cut'], base_distance=cfg['base_distance_m'],
        decision_minutes=mcfg['decision_minutes'],
        maintenance_start_hour=cfg['maintenance']['start_hour'],
        maintenance_end_hour=cfg['maintenance']['end_hour'],
        anomaly_values=cfg.get('anomaly_values'),
        pressure_min=mcfg['pressure_min'], pressure_max=mcfg['pressure_max'],
        fill_value=mcfg['fill_value'], threshold=mcfg['threshold'],
        min_gap_bins=mcfg['min_gap_bins'], valid_ratio_min=mcfg['valid_ratio_min'],
    )
    for f in args.input:
        svc.ingest(read_data(f),flush=args.flush)
    n=svc.export(out)
    print(f'配置 {cfg_path}')
    print(f'已处理至 {svc.st["last_minute"]}；每{svc.decision_minutes}分钟判断次数 '
          f'{len(svc.st["decisions"])}；候选刀数 {n}；'
          f'起始设置：刀号从 {svc.start_cut} 开始，首刀名义距离 '
          f'{svc.base_distance + svc.advance:.4f} m；请勿当作实际完整刀数。')

if __name__=='__main__': main()
