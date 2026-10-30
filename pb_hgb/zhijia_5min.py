# -*- coding: utf-8 -*-
"""
zhijia_5min.py —— 液压支架未来5分钟压力预测、80%预测区间、移架预警

方法与《高家梁煤矿40109综采工作面液压支架压力预测实验报告》第5章的“物理基线+HGB修正”一致：
  1. 由立柱压力骤降识别移架，逐时刻递推每台支架的循环状态（本循环已过时间、初撑力、上循环末阻力等）；
  2. 物理基线：当前值 + 按本循环加载强度缩放的时效增阻（Burgers型时效曲线）；
  3. HGB（梯度提升树）用35个特征（全部只用当时及以前的数据）在物理基线上做修正，得到5分钟后的压力；
  4. 80%预测区间：HGB 10%、90%分位数，两端按验证段共形校准；
  5. 移架预警：HGB分类器给出下一步（5分钟内）本架移架的概率，≥0.5时报警。

模型文件在同一文件夹的 models/ 里：hgb_final.joblib、hgb_quantile.joblib、params_5min.json。
模型用40109工作面（172架）的数据训练，只适用于这个工作面和这套监测数据。

依赖 numpy、pandas、scikit-learn、joblib（scikit-learn 版本要与训练时相同，见 params_5min.json）。

主要函数：
    predict_next(A, B, times)      用截至最后一个时刻的数据，预测下一个时刻（5分钟后）每台支架的压力
    predict_at(A, B, times, ts)    回看历史：以 ts 里的各时刻为起点做同样的预测（批量）
"""
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import joblib

MODEL_DIR = Path(__file__).resolve().parent / 'models'
WINDOW = 24                   # 当前值：最近2小时（24步）内最后一个有效读数
STEP_MIN = 5.0                # 采样间隔（分钟）
WARN = 0.5                    # 移架概率 ≥ 0.5 报警

# 移架识别与支架循环（实验报告3.1节）
DROP_MIN_PREV = 20.0          # 骤降前压力至少20 MPa
DROP_ABS, DROP_REL = 5.0, 0.2 # 单个通道一步下降 ≥ max(5 MPa, 20%)
JOINT_DROP = 3.0              # 或两个通道同一步都下降 ≥ 3 MPa
REFRACTORY = 2                # 10分钟（2步）内不重复计移架
SET_MIN, SET_WINDOW = 20.0, 3 # 初撑力：移架后0～3步内第一个 ≥ 20 MPa 的读数
PROD_WINDOW = 12              # 全工作面1小时移架数
RECENT = 6                    # 本架在 t-5～t（30分钟）内移过架算“刚移过”

_CACHE = {}


def load_models(model_dir=None):
    """读取模型和参数（只读一次，之后从缓存取）。"""
    md = Path(model_dir) if model_dir is not None else MODEL_DIR
    key = str(md.resolve())
    if key not in _CACHE:
        import sklearn
        P = json.loads((md / 'params_5min.json').read_text(encoding='utf-8'))
        need = P.get('训练时的版本', {}).get('scikit-learn')
        if need and sklearn.__version__ != need:
            warnings.warn(f'当前 scikit-learn 为 {sklearn.__version__}，模型训练时为 {need}，'
                          f'建议安装相同版本：pip install scikit-learn=={need}')
        H = joblib.load(md / 'hgb_final.joblib')
        Qm = joblib.load(md / 'hgb_quantile.joblib')
        _CACHE[key] = dict(P=P, reg=H['reg'], clf=H['clf'], q10=Qm[0.1], q90=Qm[0.9])
    return _CACHE[key]


# ---------------- 数据整理 ----------------
def _clean(X):
    X = np.array(X, dtype=np.float32, copy=True)   # 与实验时一致，用单精度
    X[X < 0] = np.nan                               # 监测系统用 -1 表示无数据
    return X


def _time_ns(times, N):
    t = pd.DatetimeIndex(times)
    if len(t) != N:
        raise ValueError(f'times 的长度（{len(t)}）应等于 A 的行数（{N}）')
    if t.tz is not None:
        t = t.tz_convert('Asia/Shanghai').tz_localize(None)   # 时刻特征按北京时间
    tm = np.asarray(t.values, dtype='datetime64[ns]').astype(np.int64)
    if N > 1 and not np.all(np.diff(tm) == int(STEP_MIN * 60 * 10 ** 9)):
        raise ValueError('times 必须按时间先后、每5分钟一行且连续；缺的时刻请补一行（压力填 NaN）')
    return tm


# ---------------- 支架循环状态（只用当时及以前的数据，逐时刻递推） ----------------
def _last_valid(X, maxlag=3):
    """前1～3步中最近的有效值。"""
    out = np.full_like(X, np.nan)
    for k in range(maxlag, 0, -1):
        v = np.full_like(X, np.nan)
        v[k:] = X[:-k]
        out = np.where(np.isfinite(v), v, out)
    return out


def _med3(d):
    """最近3个循环时长（可含NaN）的中位数，结果与 np.nanmedian 相同。"""
    v = np.sort(d[np.isfinite(d)])
    if v.size == 0:
        return np.nan
    if v.size == 2:
        return (v[0] + v[1]) / np.float32(2)
    return v[v.size // 2]


def _cycle_state(A, B):
    """识别移架，并记录每台支架的循环状态：本循环已过分钟、初撑力、上循环末阻力、循环时长、本循环最大值。"""
    N, C = A.shape
    pA, pB = _last_valid(A), _last_valid(B)
    with np.errstate(invalid='ignore'):
        sA = np.isfinite(A) & (pA >= DROP_MIN_PREV) & (pA - A >= np.maximum(DROP_ABS, DROP_REL * pA))
        sB = np.isfinite(B) & (pB >= DROP_MIN_PREV) & (pB - B >= np.maximum(DROP_ABS, DROP_REL * pB))
        jt = (np.isfinite(A) & np.isfinite(B) & (pA >= DROP_MIN_PREV) & (pB >= DROP_MIN_PREV)
              & (pA - A >= JOINT_DROP) & (pB - B >= JOINT_DROP))
    cand = sA | sB | jt
    adv = np.zeros((N, C), bool)
    last = np.full(C, -10 ** 9)
    p0 = np.full(C, np.nan, np.float32)
    pend = np.zeros(C, np.int16)
    pe_last = np.full(C, np.nan, np.float32)
    pmax = np.full(C, np.nan, np.float32)
    durs = np.full((C, 3), np.nan, np.float32)                 # 最近3个循环的时长（分钟），第0列为最近一个
    med3 = np.full(C, np.nan, np.float32)
    G = {k: np.full((N, C), np.nan, np.float32) for k in ('tau', 'p0', 'pe_last', 'dur_last', 'dur_med3', 'pmax_cycle')}
    for t in range(N):
        a = cand[t] & (t - last > REFRACTORY)
        adv[t] = a
        for j in np.flatnonzero(a):
            if last[j] >= 0:                                   # 结束上一个循环
                pe = pA[t, j]
                if np.isfinite(pe):
                    pe_last[j] = pe
                durs[j, 2] = durs[j, 1]
                durs[j, 1] = durs[j, 0]
                durs[j, 0] = (t - last[j]) * 5.0
                med3[j] = _med3(durs[j])
            last[j] = t
            p0[j] = np.nan
            pend[j] = SET_WINDOW + 1
            pmax[j] = np.nan
        look = pend > 0
        if look.any():                                         # 初撑力：观测到时才“已知”
            v = A[t]
            got = look & np.isfinite(v) & (v >= SET_MIN)
            p0[got] = v[got]
            pend[got] = 0
            pend[look & ~got] -= 1
        v = A[t]
        pmax = np.where(np.isfinite(v), np.fmax(pmax, v), pmax)
        has = last >= 0
        G['tau'][t] = np.where(has, (t - last) * 5.0, np.nan)
        G['p0'][t] = p0
        G['pe_last'][t] = pe_last
        G['dur_last'][t] = durs[:, 0]
        G['pmax_cycle'][t] = pmax
        G['dur_med3'][t] = med3
    face = adv.sum(1).astype(np.float32)
    c = np.cumsum(np.r_[0, face])
    face60 = (c[1:] - c[np.maximum(0, np.arange(1, N + 1) - PROD_WINDOW)]).astype(np.float32)
    return adv, face60, G


def _last_valid_window(A, w=WINDOW):
    """LV[t,j]：t-w+1～t 内A的最后一个有效值（当前值）；age：它距t的步数。"""
    N, C = A.shape
    LV = np.full((N, C), np.nan, np.float32)
    age = np.full((N, C), np.nan, np.float32)
    last_v = np.full(C, np.nan, np.float32)
    last_t = np.full(C, -10 ** 9)
    for t in range(N):
        ok = np.isfinite(A[t])
        last_v[ok] = A[t, ok]
        last_t[ok] = t
        inwin = (t - last_t) < w
        LV[t] = np.where(inwin, last_v, np.nan)
        age[t] = np.where(inwin, t - last_t, np.nan)
    return LV, age


def _front(adv):
    """dist：t时刻正在移架的支架中离本架最近的距离（不含本架）；appr：前沿在靠近；recent：本架30分钟内移过架。"""
    N, C = adv.shape
    k = np.arange(C)
    left = np.maximum.accumulate(np.where(adv, k, -10 ** 4), axis=1)
    right = np.minimum.accumulate(np.where(adv, k, 10 ** 4)[:, ::-1], axis=1)[:, ::-1]
    L1 = np.full_like(left, -10 ** 4)
    L1[:, 1:] = left[:, :-1]
    R1 = np.full_like(right, 10 ** 4)
    R1[:, :-1] = right[:, 1:]
    dist = np.minimum(k - L1, R1 - k)
    appr = np.zeros_like(adv)
    appr[1:] = dist[1:] < dist[:-1]
    recent = np.zeros_like(adv)
    for d in range(RECENT):
        recent[d:] |= adv[:N - d]
    return dist, appr, recent


def _lowfrac(X, w=12, thr=10.0):
    """过去w步（含t）有效读数中低于thr的比例。"""
    v = np.isfinite(X)
    low = v & (X < thr)
    N = X.shape[0]
    cv = np.vstack([np.zeros((1, X.shape[1])), np.cumsum(v, 0)])
    cl = np.vstack([np.zeros((1, X.shape[1])), np.cumsum(low, 0)])
    i = np.arange(N)
    lo = np.maximum(i + 1 - w, 0)
    nv, nl = cv[i + 1] - cv[lo], cl[i + 1] - cl[lo]
    with np.errstate(invalid='ignore', divide='ignore'):
        return np.where(nv > 0, nl / nv, np.nan).astype(np.float32)


def _band_count(adv, h):
    """t时刻 ±h 架内（不含本架）正在移架的支架数。"""
    N, C = adv.shape
    c = np.concatenate([np.zeros((N, 1), np.int32), np.cumsum(adv, axis=1, dtype=np.int32)], axis=1)
    k = np.arange(C)
    lo, hi = np.clip(k - h, 0, C), np.clip(k + h + 1, 0, C)
    return c[:, hi] - c[:, lo] - adv


def _nb(X, d):
    """邻架 j+d 的值，越界为NaN。"""
    out = np.full(X.shape, np.nan, np.float32)
    if d > 0:
        out[:, :-d] = X[:, d:]
    else:
        out[:, -d:] = X[:, :d]
    return out


def _state(A, B, tm):
    adv, face60, G = _cycle_state(A, B)
    LV, age = _last_valid_window(A)
    dist, appr, recent = _front(adv)
    hr = ((tm // 10 ** 9) % 86400) / 3600.0
    return dict(A=A, B=B, adv=adv, face60=face60, G=G, LV=LV, age=age, dist=dist, appr=appr, recent=recent,
                n5=_band_count(adv, 5), n20=_band_count(adv, 20), lowA=_lowfrac(A), lowB=_lowfrac(B),
                hs=np.sin(2 * np.pi * hr / 24), hc=np.cos(2 * np.pi * hr / 24))


def _features(st, ts, bp, horizon_min=STEP_MIN):
    """起点ts的35个特征（顺序与训练时相同）和物理基线P2。

    horizon_min 是基线外推的时间尺度：原 5 分钟头取 STEP_MIN；『下一刀』头取 dwell_min。
    """
    A, B, G, LV, age = st['A'], st['B'], st['G'], st['LV'], st['age']
    n, C = len(ts), A.shape[1]
    col = lambda v: np.broadcast_to(np.asarray(v)[:, None], (n, C))
    g = lambda x: bp['a'] * (1 - np.exp(-x / bp['b'])) + bp['c'] * x      # 平均时效曲线：移架设定后x分钟的增阻
    tt, ag, lv, p0 = G['tau'][ts], age[ts], LV[ts], G['p0'][ts]
    with np.errstate(divide='ignore', invalid='ignore'):
        dg = np.where(np.isfinite(tt), g(tt + horizon_min) - g(np.maximum(tt - 5 * ag, 0)),
                      horizon_min * bp['c'] * (ag + 1))
        gt = g(np.maximum(tt, 0))
        s = np.where(np.isfinite(p0) & (tt >= 10) & (gt > 0.5), (lv - p0) / gt, 1.0)
    s = np.clip(np.nan_to_num(s, nan=1.0), 0, 4)                         # 本循环加载强度系数
    p2 = lv + s * dg                                                      # 物理基线
    Bt = np.where(st['lowB'][ts] >= 0.9, np.nan, B[ts])                   # B通道近1小时基本都是低压：当作失效
    Bp = np.where(st['lowB'][ts - 1] >= 0.9, np.nan, B[ts - 1])
    a0 = A[ts]
    d1 = a0 - A[ts - 1]
    cols = [lv, ag, d1, A[ts - 1] - A[ts - 2], A[ts - 2] - A[ts - 3], Bt, Bt - Bp,
            tt, p0, lv - p0, G['pe_last'][ts], G['dur_last'][ts], G['dur_med3'][ts], G['pmax_cycle'][ts],
            dg, s, s * dg, st['dist'][ts], st['dist'][ts - 1], st['appr'][ts], st['recent'][ts],
            st['n5'][ts], st['n20'][ts], col(st['face60'][ts]),
            _nb(a0, -1) - lv, _nb(a0, 1) - lv, _nb(a0, -2) - lv, _nb(a0, 2) - lv, _nb(d1, -1), _nb(d1, 1),
            st['lowA'][ts], st['lowB'][ts], col(st['hs'][ts]), col(st['hc'][ts]), np.broadcast_to(np.arange(C), (n, C))]
    X = np.empty((n, C, len(cols)), np.float32)
    for i, c in enumerate(cols):
        X[..., i] = c
    return X, p2


# ---------------- 预测 ----------------
def predict_at(A, B, times, ts, model_dir=None, chunk=1000, horizon_min=STEP_MIN):
    """
    以 ts 中的每个时刻为起点，预测 horizon_min 分钟以后每台支架的压力。只用起点及以前的数据。
    默认 horizon_min=5，即下一个时刻；horizon_min=dwell_min 时为『下一刀』（本期面板口径）。
    返回字典，每项形状都是（起点数, 支架数）：
        当前值、物理基线、预测值、下限、上限（MPa；下限～上限为80%预测区间）、移架概率（下一步本架移架的概率）
    """
    M = load_models(model_dir)
    P = M['P']
    A, B = _clean(A), _clean(B)
    if A.shape != B.shape:
        raise ValueError('A、B 的形状必须相同（时刻数, 支架数）')
    N, C = A.shape
    if C != P['n_supports']:
        raise ValueError(f'模型按{P["n_supports"]}架训练，输入为{C}架')
    ts = np.atleast_1d(np.asarray(ts, dtype=np.int64))
    if ts.min() < 3 or ts.max() >= N:
        raise ValueError('起点下标应在 3 ～ 时刻数-1 之间')
    st = _state(A, B, _time_ns(times, N))
    keys = ['当前值', '物理基线', '预测值', '下限', '上限', '移架概率', '预测时长_分钟']
    out = {k: [] for k in keys}
    for i in range(0, len(ts), chunk):
        tb = ts[i:i + chunk]
        X, p2 = _features(st, tb, P['burgers'], horizon_min)
        Xf = X.reshape(-1, X.shape[-1])
        sh = p2.shape
        lo = p2 + M['q10'].predict(Xf).reshape(sh)
        hi = p2 + M['q90'].predict(Xf).reshape(sh)
        out['当前值'].append(st['LV'][tb])
        out['物理基线'].append(p2)
        out['预测值'].append(p2 + M['reg'].predict(Xf).reshape(sh))
        out['下限'].append(np.minimum(lo, hi) - P['Q'])
        out['上限'].append(np.maximum(lo, hi) + P['Q'])
        out['移架概率'].append(M['clf'].predict_proba(Xf)[:, 1].reshape(sh))
        out['预测时长_分钟'].append(np.full(sh, float(horizon_min)))
    return {k: np.concatenate(v) for k, v in out.items()}


def _state_at(A, B, times, ts):
    """按（起始下标）批量构造状态与特征；供物理基线外推与训练模块复用。"""
    A, B = _clean(A), _clean(B)
    N, C = A.shape
    ts = np.atleast_1d(np.asarray(ts, dtype=np.int64))
    if ts.min() < 3:
        # 特征用到 t-1/t-2/t-3；ts < 3 时负索引会取到数组末尾（未来数据）
        raise ValueError('起点下标应 >= 3（更早的行缺少 t-3 等历史特征）')
    if ts.max() >= N:
        raise ValueError('起点下标应小于时刻数')
    return A, B, _state(A, B, _time_ns(times, N))


def physics_baseline(A, B, times, ts, horizon_min=STEP_MIN, burgers=None, model_dir=None):
    """物理基线：把 Burgers 时效曲线从 tt 外推到 tt + horizon_min，返回 (起点数, 支架数) 的 P2。"""
    if burgers is None:
        burgers = load_models(model_dir)['P']['burgers']
    A, B, st = _state_at(A, B, times, ts)
    X, p2 = _features(st, np.atleast_1d(np.asarray(ts, dtype=np.int64)), burgers, horizon_min)
    return p2


def physics_baseline_next_cut(A, B, times, dwell_min=60.0, burgers=None, model_dir=None):
    """『下一刀』物理基线：用最后一个时刻的值，外推到 tt + dwell_min，返回 172 维 P2_next。"""
    A = _clean(A)
    N = A.shape[0]
    p2 = physics_baseline(A, B, times, [N - 1], horizon_min=dwell_min, burgers=burgers, model_dir=model_dir)
    return p2[0]


def predict_next(A, B, times, model_dir=None, warn=WARN):
    """
    实时调用：用截至最后一个时刻的数据，预测下一个时刻（5分钟后）每台支架的压力。

    参数
        A, B    两个通道的压力矩阵，形状（时刻数, 支架数），单位MPa，按时间先后排列、每5分钟一行。
                A=“压力数据”，B=“左后压力数据”；缺数据填 NaN 或 -1。应包含本工作面开采以来的数据。
        times   每一行的时刻（北京时间），长度等于时刻数。
        warn    移架预警的概率阈值，默认0.5。

    返回 (table, info)
        table   每台支架一行：支架号、当前压力、5分钟后预测压力、80%区间下限、上限（MPa）、移架概率、移架预警
        info    数据最后时刻、预测时刻、移架预警的支架号、最近2小时无数据（没有预测值）的支架号
    """
    A = _clean(A)
    N, C = A.shape
    r = predict_at(A, B, times, [N - 1], model_dir)
    t_last = pd.DatetimeIndex(times)[-1]
    prob = r['移架概率'][0].astype(np.float64)
    table = pd.DataFrame({'支架号': np.arange(1, C + 1),
                          '当前压力_MPa': r['当前值'][0].astype(np.float64).round(2),
                          '预测压力_MPa': r['预测值'][0].round(2),
                          '区间下限_MPa': r['下限'][0].round(2),
                          '区间上限_MPa': r['上限'][0].round(2),
                          '移架概率': prob.round(3),
                          '移架预警': prob >= warn})
    info = {'数据最后时刻': str(t_last),
            '预测时刻': str(t_last + pd.Timedelta(minutes=STEP_MIN)),
            '移架预警的支架': [int(j) for j in table['支架号'][table['移架预警']]],
            '最近2小时无数据的支架': [int(j) for j in table['支架号'][table['当前压力_MPa'].isna()]]}
    return table, info
