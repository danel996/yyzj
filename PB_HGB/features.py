"""特征工程：物理基线（EWMA）+ HGB 修正特征，训练与推理共用。

物理基线沿用报告 6.7 节 D6 的 EWMA：每台支架只用当前及以前各刀的有效压力，
按指数权重外推到下一刀（半衰期默认 22 刀，约一个来压周期）。HGB 不直接拟合
压力绝对值，而是拟合「实测 − 物理基线」的残差，推理时再加回基线。

输入矩阵 V 为清洗后的 (T, S) 压力，NaN 表示无效。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

FFILL_LIMIT = 10      # 无效值最多沿用前 10 刀的有效值，超出用支架均值
FACE_WIN = 20         # 全工作面来压状态的参考窗口
HALF_LIFE = 22.0      # EWMA 半衰期（刀）
# 推理所需的最少历史刀数：保证与全量历史上计算的特征完全一致。
# 物理基线使用无限记忆 EWMA，因此预测器会取库中截至基准刀的全部历史刀。
INFER_WINDOW = FFILL_LIMIT + FACE_WIN + 10


@dataclass
class Prepared:
    F: np.ndarray         # (T, S) 填充后的压力
    M: np.ndarray         # (T, S) 有效标记
    face: np.ndarray      # (T,) 全工作面均值
    face_dev: np.ndarray  # (T,) 相对近 FACE_WIN 刀均值的偏离
    dt: np.ndarray        # (T,) 进刀间隔（小时）
    base: np.ndarray      # (T+1, S) 物理基线；base[k] 是只用第 0..k-1 刀得到的第 k 刀预测


def support_means(V: np.ndarray) -> np.ndarray:
    """每台支架的历史均值；整列无有效值时退回全工作面均值。"""
    V = np.asarray(V, dtype=float)
    m = np.nanmean(np.where(np.isfinite(V), V, np.nan), axis=0) if np.isfinite(V).any() \
        else np.full(V.shape[1], np.nan)
    g = np.nanmean(m) if np.isfinite(m).any() else 30.0
    return np.where(np.isfinite(m), m, g)


def ewma_path(V: np.ndarray, half_life: float = HALF_LIFE) -> np.ndarray:
    """物理基线：P[k] 只用第 0..k-1 刀的有效值，返回 (T+1, S)。

    与 `zhijia_nextcut.ewma_path` 同口径；P[T] 即「下一刀」的基线。
    无效值（NaN）不参与加权，某支架从未出现有效值时对应位置为 NaN。
    """
    X = np.asarray(V, dtype=float)
    T, S = X.shape
    hl = max(float(half_life), 1e-6)
    alpha = 1.0 - 0.5 ** (1.0 / hl)
    decay = 1.0 - alpha
    s = np.zeros(S, dtype=float)
    w = np.zeros(S, dtype=float)
    out = np.full((T + 1, S), np.nan, dtype=float)
    for k in range(T):
        out[k] = np.where(w > 0, s / np.where(w > 0, w, 1.0), np.nan)
        x = X[k]
        ok = np.isfinite(x)
        s *= decay
        w *= decay
        s[ok] += x[ok]
        w[ok] += 1.0
    out[T] = np.where(w > 0, s / np.where(w > 0, w, 1.0), np.nan)
    return out


def prepare(V: np.ndarray, dt: np.ndarray, means: np.ndarray, inv: np.ndarray | None = None,
            half_life: float = HALF_LIFE) -> Prepared:
    """填充无效值并计算全工作面状态与物理基线。

    inv 标记 -1 无效值：优先用同一刀其他支架的有效均值填充，整刀无有效值时用
    该支架均值；其余无效值沿用前值，再退回支架均值。
    """
    V = np.asarray(V, dtype=float)
    M = np.isfinite(V)
    F = pd.DataFrame(V).ffill(limit=FFILL_LIMIT).to_numpy()
    if inv is not None and np.any(inv):
        cnt = M.sum(axis=1)
        row = np.where(M, V, 0.0).sum(axis=1) / np.maximum(cnt, 1)
        fill = np.where((cnt > 0)[:, None], row[:, None], means[None, :])
        F = np.where(np.asarray(inv, dtype=bool), fill, F)
    F = np.where(np.isfinite(F), F, means[None, :])
    face = F.mean(axis=1)
    roll = pd.Series(face).rolling(FACE_WIN, min_periods=1).mean().to_numpy()
    base = ewma_path(V, half_life)
    # 首刀之前、或某支架从未有效时没有基线：用训练期支架均值兜底，保证特征有限。
    base = np.where(np.isfinite(base), base, means[None, :])
    return Prepared(F=F, M=M, face=face, face_dev=face - roll,
                    dt=np.asarray(dt, dtype=float), base=base)


def valid_inputs(T: int, lags: int) -> np.ndarray:
    """可作为输入的刀索引 t（需要 lags 刀历史）。"""
    return np.arange(lags - 1, T)


def _nb(F_row: np.ndarray, off: int) -> np.ndarray:
    """相邻支架（端部取边界值）。"""
    S = F_row.shape[-1]
    idx = np.clip(np.arange(S) + off, 0, S - 1)
    return F_row[..., idx]


def baseline_next(P: Prepared, t_idx: np.ndarray) -> np.ndarray:
    """第 t_idx 刀对应目标刀（t+1）的物理基线，形状 (n, S)。"""
    return P.base[np.asarray(t_idx) + 1]


def tabular(P: Prepared, t_idx: np.ndarray, lags: int) -> np.ndarray:
    """HGB 特征，按 (t, 支架) 展开，形状 (len(t_idx)*S, n_features)。"""
    t_idx = np.asarray(t_idx)
    S = P.F.shape[1]
    win = np.stack([P.F[t_idx - k] for k in range(lags)], axis=-1)       # (n, S, L)
    mwin = np.stack([P.M[t_idx - k] for k in range(lags)], axis=-1)
    cur, prev = P.F[t_idx], P.F[t_idx - 1]
    cols = [win[..., k] for k in range(lags)]
    for off in (-2, -1, 1, 2):
        cols += [_nb(cur, off), _nb(prev, off)]
    cols += [win.mean(-1), win.std(-1), mwin.sum(-1).astype(float)]
    bcast = lambda a: np.repeat(a[t_idx][:, None], S, axis=1)
    cols += [bcast(P.face), bcast(P.face_dev), bcast(P.dt)]
    cols.append(np.broadcast_to(np.linspace(0, 1, S)[None, :], cur.shape))
    b_cur, b_next = P.base[t_idx], P.base[t_idx + 1]
    cols += [b_next, b_cur, b_next - b_cur, cur - b_cur, cur - b_next]
    return np.stack(cols, axis=-1).reshape(len(t_idx) * S, -1)


def n_tabular(lags: int) -> int:
    return lags + 20


def persistence(P: Prepared, t_idx: np.ndarray) -> np.ndarray:
    """基线：沿用上一刀（填充后）的值。"""
    return P.F[np.asarray(t_idx)].reshape(-1)


def targets(V: np.ndarray, t_idx: np.ndarray) -> np.ndarray:
    return np.asarray(V, dtype=float)[np.asarray(t_idx) + 1].reshape(-1)
