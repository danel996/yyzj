"""特征工程：训练与推理共用，只使用第 t 刀及之前的数据预测第 t+1 刀。

输入矩阵 V 为清洗后的 (T, S) 压力，NaN 表示无效。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

FFILL_LIMIT = 10      # 无效值最多沿用前 10 刀的有效值，超出用支架均值
FACE_WIN = 20         # 全工作面来压状态的参考窗口
# 推理所需的最少历史刀数：保证与全量历史上计算的特征完全一致
INFER_WINDOW = FFILL_LIMIT + FACE_WIN + 10
LSTM_CHANNELS = 5


@dataclass
class Prepared:
    F: np.ndarray         # (T, S) 填充后的压力
    M: np.ndarray         # (T, S) 有效标记
    face: np.ndarray      # (T,) 全工作面均值
    face_dev: np.ndarray  # (T,) 相对近 FACE_WIN 刀均值的偏离
    dt: np.ndarray        # (T,) 进刀间隔（小时）


def support_means(V: np.ndarray) -> np.ndarray:
    m = np.nanmean(np.where(np.isfinite(V), V, np.nan), axis=0) if np.isfinite(V).any() else np.full(V.shape[1], np.nan)
    g = np.nanmean(m) if np.isfinite(m).any() else 30.0
    return np.where(np.isfinite(m), m, g)


def prepare(V: np.ndarray, dt: np.ndarray, means: np.ndarray, inv: np.ndarray | None = None) -> Prepared:
    """inv 标记 -1 无效值：优先用同一刀（相同推进位置）其他支架的有效均值填充，
    整刀无有效值时用该支架（相同长度位置）均值。其余无效值沿用前值，再退回支架均值。"""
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
    return Prepared(F=F, M=M, face=face, face_dev=face - roll, dt=np.asarray(dt, dtype=float))


def valid_inputs(T: int, lags: int) -> np.ndarray:
    """可作为输入的刀索引 t（需要 lags 刀历史）。"""
    return np.arange(lags - 1, T)


def _nb(F_row: np.ndarray, off: int) -> np.ndarray:
    """相邻支架（端部取边界值）。"""
    S = F_row.shape[-1]
    idx = np.clip(np.arange(S) + off, 0, S - 1)
    return F_row[..., idx]


def tabular(P: Prepared, t_idx: np.ndarray, lags: int) -> np.ndarray:
    """RF 特征，按 (t, 支架) 展开，形状 (len(t_idx)*S, n_features)。"""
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
    return np.stack(cols, axis=-1).reshape(len(t_idx) * S, -1)


def n_tabular(lags: int) -> int:
    return lags + 8 + 3 + 3 + 1


def sequences(P: Prepared, t_idx: np.ndarray, lags: int, mu: float, sigma: float) -> np.ndarray:
    """LSTM 序列 (len(t_idx)*S, lags, 5)：本支架、左右邻、全工作面均值（标准化）、有效标记。"""
    t_idx = np.asarray(t_idx)
    S = P.F.shape[1]
    steps = []
    for k in range(lags - 1, -1, -1):
        row = P.F[t_idx - k]
        z = lambda a: (a - mu) / sigma
        steps.append(np.stack([
            z(row), z(_nb(row, -1)), z(_nb(row, 1)),
            np.repeat(z(P.face[t_idx - k])[:, None], S, axis=1),
            P.M[t_idx - k].astype(float),
        ], axis=-1))
    return np.stack(steps, axis=2).reshape(len(t_idx) * S, lags, LSTM_CHANNELS).astype(np.float32)


def persistence(P: Prepared, t_idx: np.ndarray) -> np.ndarray:
    """基线：沿用上一刀（填充后）的值。"""
    return P.F[np.asarray(t_idx)].reshape(-1)


def targets(V: np.ndarray, t_idx: np.ndarray) -> np.ndarray:
    return np.asarray(V, dtype=float)[np.asarray(t_idx) + 1].reshape(-1)
