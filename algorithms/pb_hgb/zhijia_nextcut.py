# -*- coding: utf-8 -*-
"""
按推进距离预测下一刀：每台支架下一刀的压力（40109总推进距离矿压数据集）

输入：xlsx，三列 工作面距离/m、工作面长度/m、顶板压力/Mpa（每刀0.865 m × 每1.75 m一个点）
方法：报告6.7节D6 EWMA（指数加权平均，半衰期22刀≈19 m，取一个来压周期）。-1 视为缺失；低于15 MPa的值视为异常，不作为输入。
只用当前及以前各刀的数据。依赖：numpy、pandas、openpyxl。

用法：
    import zhijia_nextcut as zn
    pos, ylen, M = zn.load_xlsx('40109总推进距离矿压数据集.xlsx')
    table = zn.predict_next(pos, ylen, M)          # 用全部已采数据预测下一刀
    zn.backtest(M, pos)                            # 逐刀滚动回测，打印误差
"""
import numpy as np
import pandas as pd

STEP = 0.865      # 每刀推进距离 m
HALF_LIFE = 22    # EWMA半衰期（刀），取一个来压周期（同报告6.7节D6）
LOW = 15.0        # 低于此值（MPa）不作为输入
WARMUP = 24       # 前24刀（约20 m）不评价


def load_xlsx(path, sheet=0):
    d = pd.read_excel(path, sheet_name=sheet)
    d = d.iloc[:, :3]
    d.columns = ['x', 'y', 'p']
    d = d.dropna(subset=['x', 'y'])
    M = d.pivot_table(index='x', columns='y', values='p', aggfunc='mean')
    M = M.sort_index().sort_index(axis=1)
    A = M.to_numpy(float, copy=True)
    A[A <= 0] = np.nan                       # -1 = 缺失
    return M.index.to_numpy(float), M.columns.to_numpy(float), A


def ewma_path(M, half_life=HALF_LIFE, low=LOW):
    """P[k] = 只用第0..k-1刀得到的第k刀预测值（k=K时即下一刀）。"""
    X = M.copy()
    X[X < low] = np.nan
    K, J = X.shape
    a = 1 - 0.5 ** (1 / half_life)
    s = np.zeros(J); w = np.zeros(J)
    P = np.full((K + 1, J), np.nan)
    for k in range(K):
        P[k] = np.where(w > 0, s / np.where(w > 0, w, 1), np.nan)
        ok = ~np.isnan(X[k])
        s *= (1 - a); w *= (1 - a)
        s[ok] += X[k, ok]; w[ok] += 1
    P[K] = np.where(w > 0, s / np.where(w > 0, w, 1), np.nan)
    return P


def predict_next(pos, ylen, M, half_life=HALF_LIFE, q=(0.10, 0.90)):
    """返回下一刀每台支架的预测压力和80%范围（范围来自以前各刀的预测误差分位数）。"""
    P = ewma_path(M, half_life)
    R = (M - P[:-1])[WARMUP:]
    R = R[~np.isnan(R)]
    lo, hi = np.quantile(R, q) if R.size else (np.nan, np.nan)
    nxt = pos[-1] + STEP
    return pd.DataFrame({
        '支架号': np.arange(1, len(ylen) + 1),
        '工作面长度/m': ylen,
        '下一刀推进距离/m': np.round(nxt, 3),
        '预测压力/MPa': np.round(P[-1], 2),
        '范围下限/MPa': np.round(P[-1] + lo, 2),
        '范围上限/MPa': np.round(P[-1] + hi, 2),
    })


def _score(Y, Q):
    ok = ~np.isnan(Y) & ~np.isnan(Q)
    e = np.abs(Q[ok] - Y[ok]); dl = e / Y[ok]
    return dict(MAE=e.mean(), d20=100 * (dl < .2).mean(), d30=100 * (dl < .3).mean(), n=int(ok.sum()))


def backtest(M, pos, half_life=HALF_LIFE, test_from_m=256.905):
    """逐刀滚动：每刀只用以前的刀预测。分段：20 m～test_from_m、test_from_m以后。"""
    P = ewma_path(M, half_life)[:-1]
    L = np.full_like(M, np.nan); last = np.full(M.shape[1], np.nan)   # LC：上一刀
    X = M.copy(); X[X < LOW] = np.nan
    for k in range(len(M)):
        L[k] = last; ok = ~np.isnan(X[k]); last[ok] = X[k, ok]
    t = int(np.searchsorted(pos, test_from_m - 1e-6))
    # 80%范围：只用测试段以前的误差
    R = (M - P)[WARMUP:t]; R = R[~np.isnan(R)]
    lo, hi = np.quantile(R, [0.10, 0.90])
    rows = []
    for name, a, b in [(f'{pos[WARMUP]:.1f}～{pos[t-1]:.1f} m', WARMUP, t),
                       (f'{pos[t]:.1f}～{pos[-1]:.1f} m', t, len(M))]:
        for meth, Q in [('EWMA', P), ('LC上一刀', L)]:
            s = _score(M[a:b], Q[a:b]); s.update(区段=name, 方法=meth); rows.append(s)
        Y = M[a:b]; Q = P[a:b]; ok = ~np.isnan(Y) & ~np.isnan(Q)
        rows[-2]['80%范围覆盖率'] = 100 * ((Y[ok] >= Q[ok] + lo) & (Y[ok] <= Q[ok] + hi)).mean()
    out = pd.DataFrame(rows)[['区段', '方法', 'MAE', 'd20', 'd30', '80%范围覆盖率', 'n']]
    out = out.rename(columns={'MAE': 'MAE/MPa', 'd20': 'δ<20%占比/%', 'd30': 'δ<30%占比/%'})
    return out.round(3), P
