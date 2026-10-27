"""40109 宽表读取与清洗。

宽表结构：第 1 行标题，第 2 行列名（相对刀数, 推进距离/m, 进刀时间, 1#..172#），之后每行一刀。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from yyzj.config import Config


@dataclass
class CutTable:
    cut_no: np.ndarray        # (T,) int
    distance_m: np.ndarray    # (T,) float
    cut_time: list            # (T,) ISO 字符串
    values: np.ndarray        # (T, S) 原始读数（含 -1）

    def __len__(self):
        return len(self.cut_no)


def load_history(cfg: Config) -> CutTable:
    raw = pd.read_excel(cfg.path(cfg.face.history_xlsx), header=None)
    df = raw.iloc[2:].reset_index(drop=True)
    n = cfg.face.n_supports
    values = df.iloc[:, 3:3 + n].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    if values.shape[1] != n:
        raise ValueError(f"历史数据支架数 {values.shape[1]} 与配置 {n} 不一致")
    times = pd.to_datetime(df.iloc[:, 2], errors="coerce")
    return CutTable(
        cut_no=pd.to_numeric(df.iloc[:, 0]).to_numpy(int),
        distance_m=pd.to_numeric(df.iloc[:, 1]).to_numpy(float),
        cut_time=[t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else None for t in times],
        values=values,
    )


def clean(values: np.ndarray, cfg: Config) -> np.ndarray:
    """无效值（-1、空值、移架低压、超量程）置为 NaN。"""
    v = np.asarray(values, dtype=float).copy()
    c = cfg.clean
    bad = ~np.isfinite(v) | (v == c.invalid_value) | (v < c.min_valid_mpa) | (v > c.max_valid_mpa)
    v[bad] = np.nan
    return v


def invalid_mask(values: np.ndarray, cfg: Config) -> np.ndarray:
    """传感器无效值（-1）的位置。这些点不作预测目标，作为输入时按邻域均值填充。"""
    return np.asarray(values, dtype=float) == cfg.clean.invalid_value


def matrix_from_cuts(cuts: list[dict], cfg: Config, training: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """本地库记录 → (清洗后压力 V, 进刀间隔 dt, -1 无效值标记 inv)。

    training=True：只用审核通过的刀；未通过的刀整行置空（保留时间位置）。
    training=False（推理）：除被驳回的刀外全部使用。两种情况都屏蔽审核剔除的支架。
    """
    n = cfg.face.n_supports
    V = np.full((len(cuts), n), np.nan)
    for i, c in enumerate(cuts):
        usable = c["status"] in ("approved", "auto_approved") if training else c["status"] != "rejected"
        if not usable:
            continue
        row = np.array([np.nan if x is None else x for x in c["values"]], dtype=float)
        if len(row) != n:
            continue
        for s in c.get("excluded") or []:
            if 1 <= s <= n:
                row[s - 1] = np.nan
        V[i] = row
    return clean(V, cfg), interval_hours([c["cut_time"] for c in cuts]), invalid_mask(V, cfg)


def interval_hours(cut_time: list) -> np.ndarray:
    """每刀与上一刀的进刀间隔（小时），首刀与缺失取中位数。"""
    t = pd.to_datetime(pd.Series(cut_time), errors="coerce")
    dt = t.diff().dt.total_seconds().to_numpy() / 3600.0
    dt[~np.isfinite(dt) | (dt < 0)] = np.nan
    med = np.nanmedian(dt) if np.isfinite(dt).any() else 1.25
    dt[np.isnan(dt)] = med
    return np.clip(dt, 0.0, 48.0)
