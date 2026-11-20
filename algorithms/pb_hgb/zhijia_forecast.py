# -*- coding: utf-8 -*-
"""
zhijia_forecast.py —— 液压支架前方压力水平预测（按推进距离）

方法与《高家梁煤矿40109综采工作面液压支架压力预测实验报告》第6章一致：
  1. 由立柱压力骤降识别移架；中部支架累计移架次数的中位数作为工作面累计刀数，乘截深得推进距离；
  2. 按“刀位”切分时间窗，统计每架每刀的最大压力，并按时效规律修正到“每刀停留60分钟”；
  3. 前方压力水平 = 本架历史平均；80%范围 = 本架历史10%～90%分位数，上下各放宽0.25 MPa；
  4. 下一刀压力 = 本架历史的指数加权平均（半衰期22刀，约一个来压步距）。

只依赖 numpy 和 pandas（用 load_excel 读Excel时还需要 openpyxl）。

主要函数：
    forecast_ahead(A, B)        输入两个通道的压力矩阵，返回每台支架的前方压力水平、80%范围、下一刀压力
    load_excel(files_A, files_B) 读取监测系统导出的“压力数据”“左后压力数据”Excel，得到上面需要的矩阵
"""
import warnings
import numpy as np
import pandas as pd

JIE = 0.865          # 截深（m），采煤机往返一次进一刀
STEP_MIN = 5.0       # 采样间隔（分钟）
START_M = 20.0       # 开采初期前20 m不参与统计
D_WIDEN = 0.25       # 80%范围上下各放宽的量（MPa）
HALF_LIFE = 22       # “下一刀”指数加权平均的半衰期（刀）

# 移架识别规则（实验报告3.1节）
DROP_MIN_PREV = 20.0          # 骤降前压力至少20 MPa
DROP_ABS, DROP_REL = 5.0, 0.2 # 单个通道一步下降 ≥ max(5 MPa, 20%)
JOINT_DROP = 3.0              # 或两个通道同一步都下降 ≥ 3 MPa
REFRACTORY = 2                # 10分钟（2步）内不重复计移架


def _clean(X):
    X = np.array(X, dtype=np.float32, copy=True)   # 与实验时一致，用单精度（骤降判断在边界上的取舍与实验结果完全相同）
    X[X < 0] = np.nan                               # 监测系统用 -1 表示无数据
    return X


def _mid(C, n_supports=None):
    """推算工作面刀数用的中部支架（端头支架的移架识别偏少）。172架时为21#～152#。

    n_supports 给定时按该工作面支架数等比缩放；默认 172 架（与预训练模型一致）。
    """
    total = int(n_supports or 172)
    lo, hi = int(round(C * 20 / total)), int(round(C * 152 / total))
    return slice(min(lo, max(hi - 1, 0)), max(hi, lo + 1))


def _last_valid(X, maxlag=3):
    """前1～3步中最近的有效值（只看过去）。"""
    out = np.full_like(X, np.nan)
    for k in range(maxlag, 0, -1):
        v = np.full_like(X, np.nan)
        v[k:] = X[:-k]
        out = np.where(np.isfinite(v), v, out)
    return out


def detect_advances(A, B):
    """识别移架，返回与A同形状的布尔矩阵（True表示该支架在该时刻移架）。"""
    pA, pB = _last_valid(A), _last_valid(B)
    with np.errstate(invalid='ignore'):
        sA = np.isfinite(A) & (pA >= DROP_MIN_PREV) & (pA - A >= np.maximum(DROP_ABS, DROP_REL * pA))
        sB = np.isfinite(B) & (pB >= DROP_MIN_PREV) & (pB - B >= np.maximum(DROP_ABS, DROP_REL * pB))
        jt = (np.isfinite(A) & np.isfinite(B) & (pA >= DROP_MIN_PREV) & (pB >= DROP_MIN_PREV)
              & (pA - A >= JOINT_DROP) & (pB - B >= JOINT_DROP))
    cand = sA | sB | jt
    N, C = A.shape
    adv = np.zeros((N, C), bool)
    last = np.full(C, -10 ** 9)
    for t in range(N):
        a = cand[t] & (t - last > REFRACTORY)
        adv[t] = a
        last[a] = t
    return adv


def cut_table(A, adv, step_min=STEP_MIN, include_last=False, jie_m=JIE, n_supports=None):
    """按刀位切窗口。返回 pos（每刀推进位置，m）、dur（每刀停留时长，分钟）、M（每架每刀最大压力，刀数×支架数）。
    include_last=False 时不含最后一个还没结束的刀位窗口（实时使用时它的数据还不完整）。"""
    N, C = A.shape
    K = np.median(np.cumsum(adv, axis=0)[:, _mid(C, n_supports)], axis=1)
    kt = np.floor(K).astype(int)
    st = np.r_[0, np.flatnonzero(np.diff(kt)) + 1]
    en = np.r_[st[1:], N]
    keep = kt[st] >= 1
    if not include_last:
        keep[-1] = False
    st, en = st[keep], en[keep]
    M = np.full((len(st), C), np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        for i, (s, e) in enumerate(zip(st, en)):
            M[i] = np.nanmax(A[s:e], axis=0)
    return kt[st] * float(jie_m), (en - st) * float(step_min), M


def _normalize(pos, dur, M, C, origin_m=None, start_m=START_M):
    """时效修正：每刀压力修正到停留60分钟。系数只用 origin_m 以前的数据估计。"""
    tr = pos >= start_m
    if origin_m is not None:
        tr &= pos < origin_m
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        fa = np.nanmean(M[tr][:, _mid(C)], axis=1)
    ok = np.isfinite(fa)
    beta = float(np.polyfit(np.log(dur[tr][ok]), fa[ok], 1)[0])
    return M - beta * np.log(dur / 60.0)[:, None], beta, tr


def _ewma(H, half_life=HALF_LIFE):
    w = 0.5 ** (np.arange(len(H))[::-1] / half_life)[:, None]
    ok = np.isfinite(H)
    num = (np.where(ok, H, 0.0) * w).sum(axis=0)
    den = (ok * w).sum(axis=0)
    return np.where(ok.any(axis=0), num / np.maximum(den, 1e-12), np.nan)


def forecast_ahead(A, B, dwell_min=60.0, origin_m=None, start_m=START_M, step_min=STEP_MIN, d=D_WIDEN,
                   jie_m=JIE, n_supports=None):
    """
    预测每台支架前方的压力水平。

    参数
        A, B       两个通道的压力矩阵，形状（时刻数, 支架数），单位MPa，按时间先后排列、每5分钟一行。
                   A=“压力数据”，B=“左后压力数据”；缺数据填 NaN 或 -1。应包含本工作面开采以来的数据。
        dwell_min  每刀预计停留时间（分钟），默认60（实验数据的中位数）；停得越久，压力越高。
        origin_m   只用这个推进位置（m）以前的数据；None表示用目前已有的全部数据（实时使用时用None）。
        jie_m      截深（m）；应与 [face].step_m 一致。
        n_supports 支架数；用于推算中部支架范围，默认 172。

    返回 (table, info)
        table  每台支架一行：支架号、前方压力水平、80%范围下限、80%范围上限、下一刀压力（MPa，均为每刀最大压力）
        info   当前推进位置（m）、参与统计的刀数、时效修正系数等
    """
    A, B = _clean(A), _clean(B)
    if A.shape != B.shape:
        raise ValueError('A、B 的形状必须相同（时刻数, 支架数）')
    N, C = A.shape
    adv = detect_advances(A, B)
    pos, dur, M = cut_table(A, adv, step_min, jie_m=jie_m, n_supports=n_supports)
    Y, beta, tr = _normalize(pos, dur, M, C, origin_m, start_m)
    H = Y[tr]
    if len(H) < 20:
        raise ValueError(f'可用的刀数太少（{len(H)}刀），至少需要推进 {start_m:.0f} m 以后再积累20刀以上的数据')
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)
        level = np.nanmean(H, axis=0)
        lo = np.nanpercentile(H, 10, axis=0) - d
        hi = np.nanpercentile(H, 90, axis=0) + d
    nxt = _ewma(H)
    adj = beta * np.log(dwell_min / 60.0)
    table = pd.DataFrame({'支架号': np.arange(1, C + 1),
                          '前方压力水平_MPa': level + adj,
                          '范围下限_MPa': lo + adj,
                          '范围上限_MPa': hi + adj,
                          '下一刀压力_MPa': nxt + adj}).round(2)
    info = {'当前推进位置_m': round(float(pos[tr][-1] + JIE), 1),
            '参与统计的刀数': int(tr.sum()),
            '时效修正系数': round(beta, 3),
            '每刀停留时间_分钟': dwell_min}
    return table, info


def load_excel(files_A, files_B, step_min=STEP_MIN):
    """
    读取监测系统导出的Excel（第1行为“压力云图数据表…”，第2行为表头“1#、2#……”，第1列为时间）。
    files_A：“压力数据”文件列表；files_B：“左后压力数据”文件列表（时段一一对应即可，顺序不限）。
    返回 times（时间）、A、B（形状：时刻数×支架数，缺数据为NaN），已对齐到5分钟网格。
    """
    def read(files):
        parts = []
        for f in files:
            df = pd.read_excel(f, header=1, dtype=str)
            t = pd.to_datetime(df.iloc[:, 0], errors='coerce')
            df = df.iloc[:, 1:].apply(pd.to_numeric, errors='coerce')
            df.index = t
            parts.append(df[t.notna().values])
        out = pd.concat(parts).sort_index()
        return out[~out.index.duplicated()]
    dA, dB = read(files_A), read(files_B)
    grid = pd.date_range(min(dA.index.min(), dB.index.min()), max(dA.index.max(), dB.index.max()),
                         freq=f'{int(step_min)}min')
    A = dA.reindex(grid).to_numpy(dtype=np.float64, copy=True)
    B = dB.reindex(grid).to_numpy(dtype=np.float64, copy=True)
    A[A < 0] = np.nan
    B[B < 0] = np.nan
    return grid, A, B
