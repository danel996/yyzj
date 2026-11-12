"""工作面标准逐刀宽表读取与清洗。

宽表列：相对刀数, 推进距离/m, 进刀时间, 1#..N#；兼容首行标题 + 列名或只有列名。
"""
from __future__ import annotations

import re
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
    """读取标准逐刀表。

    兼容两种表头：首行标题 + 第二行列名（40109 历史表），或只有一行列名（转换程序输出）。
    按列名识别“相对刀数/推进距离/进刀时间”，支架列按 `1#..N#` 识别。
    """
    raw = pd.read_excel(cfg.path(cfg.face.history_xlsx), header=None)
    n = cfg.face.n_supports

    header_idx = None
    for i in range(min(10, len(raw))):
        values = {str(x).strip() for x in raw.iloc[i].tolist() if pd.notna(x)}
        if "相对刀数" in values:
            header_idx = i
            break
    if header_idx is None:
        raise ValueError("历史数据缺少‘相对刀数’列名")

    headers = [str(x).strip() if pd.notna(x) else "" for x in raw.iloc[header_idx].tolist()]

    def col(*names: str) -> int | None:
        for name in names:
            if name in headers:
                return headers.index(name)
        return None

    cut_i = col("相对刀数")
    dist_i = col("推进距离/m", "推进距离")
    time_i = col("进刀时间")
    if cut_i is None or time_i is None:
        raise ValueError("历史数据缺少必要列：相对刀数/进刀时间")

    support_cols: list[tuple[int, int]] = []
    for j, name in enumerate(headers):
        m = re.fullmatch(r"(\d+)#", name)
        if m:
            support_cols.append((int(m.group(1)), j))
    support_cols.sort()
    if len(support_cols) != n:
        if len(headers) >= 3 + n:
            support_cols = [(i + 1, 3 + i) for i in range(n)]
        else:
            raise ValueError(f"历史数据支架列数 {len(support_cols)} 与配置 {n} 不一致")

    df = raw.iloc[header_idx + 1:].reset_index(drop=True)
    values = df.iloc[:, [j for _, j in support_cols]].apply(pd.to_numeric, errors="coerce").to_numpy(float)
    times = pd.to_datetime(df.iloc[:, time_i], errors="coerce")
    return CutTable(
        cut_no=pd.to_numeric(df.iloc[:, cut_i]).to_numpy(int),
        distance_m=(pd.to_numeric(df.iloc[:, dist_i], errors="coerce").to_numpy(float)
                    if dist_i is not None else np.full(len(df), np.nan)),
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
