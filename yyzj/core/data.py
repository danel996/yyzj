"""工作面标准逐刀宽表读取与清洗。

支持两种历史表：
- 宽表：`相对刀数 | 推进距离/m | 进刀时间 | 1#..N#`
- 长表：`工作面距离/m | 工作面长度/m | 顶板压力/Mpa`（可含时间列），自动 pivot 成宽表。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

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


@dataclass
class HistoryInfo:
    """历史表体检结果；由 load_history_file() 返回，不直接落库。"""

    format: str                       # wide / long
    n_supports: int
    support_spacing_m: float | None
    step_m: float | None
    face_length_m: float | None
    cut_count: int
    # 体检阶段等于 cut_count；导入后按质检结果回填实际审核通过数
    approved_cut_count: int
    time_span_hours: float | None
    missing_ratio: float
    invalid_ratio: float
    distance_monotonic: bool
    duplicate_distances: int
    issues: list[dict]

    def as_dict(self) -> dict:
        return asdict(self)


def _header_values(raw: pd.DataFrame, i: int) -> list[str]:
    return [str(x).strip() if pd.notna(x) else "" for x in raw.iloc[i].tolist()]


def _find_header(raw: pd.DataFrame, required: set[str]) -> int | None:
    for i in range(min(10, len(raw))):
        values = {v for v in _header_values(raw, i) if v}
        if required <= values:
            return i
    return None


def _first_col(headers: list[str], *names: str) -> int | None:
    for name in names:
        if name in headers:
            return headers.index(name)
    return None


def _median_step(distances: np.ndarray, cut_no: np.ndarray | None = None) -> float | None:
    d = np.asarray(distances, dtype=float)
    d = d[np.isfinite(d)]
    if len(d) >= 2:
        diffs = np.diff(d)
        diffs = diffs[diffs > 0]
        if len(diffs):
            return round(float(np.median(diffs)), 3)
    if cut_no is not None and len(d) and len(cut_no) == len(distances):
        last_cut = float(cut_no[-1])
        if last_cut > 0 and np.isfinite(d[-1]):
            return round(float(d[-1]) / last_cut, 3)
    return None


def _history_info(fmt: str, cut_no, distance, cut_time, values, *,
                  support_spacing_m: float | None,
                  face_length_m: float | None = None) -> HistoryInfo:
    v = np.asarray(values, dtype=float)
    total = v.size
    missing = float(np.mean(~np.isfinite(v))) if total else 0.0
    # 与 PINN/LightGBM 的口径一致：非有限值或 <=0 视为无效/未初撑
    invalid = float(np.mean(~np.isfinite(v) | (v <= 0))) if total else 0.0
    d = np.asarray(distance, dtype=float)
    finite_d = d[np.isfinite(d)]
    diffs = np.diff(finite_d) if len(finite_d) >= 2 else np.array([])
    monotonic = bool(np.all(diffs >= -1e-9)) if len(diffs) else True
    dup = int(len(finite_d) - len(np.unique(finite_d))) if len(finite_d) else 0
    step = _median_step(d, np.asarray(cut_no, dtype=float) if cut_no is not None else None)
    times = pd.to_datetime(pd.Series(cut_time), errors="coerce")
    span = None
    if times.notna().any():
        span = round(float((times.max() - times.min()).total_seconds() / 3600.0), 2)
    n = int(np.asarray(values).shape[1]) if np.asarray(values).ndim == 2 else 0
    spacing = float(support_spacing_m) if support_spacing_m is not None else None
    length = float(face_length_m) if face_length_m is not None else (
        round(n * spacing, 3) if spacing is not None and n else None)
    issues: list[dict] = []
    if not monotonic:
        issues.append({"level": "error", "code": "distance_not_monotonic",
                       "field": "distance_m", "message": "推进距离不是单调递增"})
    if dup:
        issues.append({"level": "error", "code": "distance_duplicate",
                       "field": "distance_m", "message": f"存在 {dup} 处重复推进距离"})
    if spacing is None:
        issues.append({"level": "error", "code": "spacing_missing",
                       "field": "support_spacing_m",
                       "message": "无法得到支架间距；宽表请手工录入，长表请提供工作面长度"})
    if step is None:
        issues.append({"level": "error", "code": "step_missing",
                       "field": "step_m", "message": "无法从历史推进距离推断 step_m"})
    if missing > 0.08:
        issues.append({"level": "warning", "code": "missing_high",
                       "field": "values", "message": f"缺失率 {missing:.1%} 高于建议阈值 8%"})
    if invalid > 0.20:
        issues.append({"level": "error", "code": "invalid_high",
                       "field": "values", "message": f"无效读数比例 {invalid:.1%} 高于 20%"})
    return HistoryInfo(
        format=fmt, n_supports=n, support_spacing_m=spacing, step_m=step,
        face_length_m=length, cut_count=len(cut_no), approved_cut_count=len(cut_no),
        time_span_hours=span, missing_ratio=round(missing, 4),
        invalid_ratio=round(invalid, 4), distance_monotonic=monotonic,
        duplicate_distances=dup, issues=issues,
    )


def _load_wide(raw: pd.DataFrame, header_idx: int, n_supports: int | None,
               support_spacing_m: float | None) -> tuple[CutTable, HistoryInfo]:
    headers = _header_values(raw, header_idx)
    cut_i = _first_col(headers, "相对刀数")
    dist_i = _first_col(headers, "推进距离/m", "推进距离")
    time_i = _first_col(headers, "进刀时间")
    if cut_i is None or time_i is None:
        raise ValueError("历史数据缺少必要列：相对刀数/进刀时间")

    support_cols: list[tuple[int, int]] = []
    for j, name in enumerate(headers):
        m = re.fullmatch(r"(\d+)#", name)
        if m:
            support_cols.append((int(m.group(1)), j))
    support_cols.sort()
    n = len(support_cols)
    if n_supports is not None and n != int(n_supports):
        if len(headers) >= 3 + int(n_supports):
            support_cols = [(i + 1, 3 + i) for i in range(int(n_supports))]
            n = int(n_supports)
        else:
            raise ValueError(f"历史数据支架列数 {n} 与配置 {n_supports} 不一致")

    df = raw.iloc[header_idx + 1:].reset_index(drop=True)
    values = df.iloc[:, [j for _, j in support_cols]].apply(
        pd.to_numeric, errors="coerce").to_numpy(float)
    cut_no = pd.to_numeric(df.iloc[:, cut_i], errors="coerce").to_numpy(float)
    if not np.all(np.isfinite(cut_no)):
        raise ValueError("历史数据存在非数字刀号")
    times = pd.to_datetime(df.iloc[:, time_i], errors="coerce")
    cut_time = [t.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(t) else None for t in times]
    distance = (pd.to_numeric(df.iloc[:, dist_i], errors="coerce").to_numpy(float)
                if dist_i is not None else np.full(len(df), np.nan))
    table = CutTable(cut_no=cut_no.astype(int), distance_m=distance,
                     cut_time=cut_time, values=values)
    info = _history_info("wide", table.cut_no, distance, cut_time, values,
                         support_spacing_m=support_spacing_m)
    return table, info


def _load_long(raw: pd.DataFrame, header_idx: int, n_supports: int | None,
               support_spacing_m: float | None) -> tuple[CutTable, HistoryInfo]:
    headers = _header_values(raw, header_idx)
    dist_i = _first_col(headers, "工作面距离/m", "工作面距离")
    length_i = _first_col(headers, "工作面长度/m", "工作面长度")
    pressure_i = _first_col(headers, "顶板压力/Mpa", "顶板压力/MPa", "顶板压力")
    time_i = _first_col(headers, "进刀时间", "时间")
    if dist_i is None or length_i is None or pressure_i is None:
        raise ValueError("长表缺少必要列：工作面距离/m、工作面长度/m、顶板压力/Mpa")

    df = raw.iloc[header_idx + 1:].copy()
    df["__distance__"] = pd.to_numeric(df.iloc[:, dist_i], errors="coerce")
    df["__length__"] = pd.to_numeric(df.iloc[:, length_i], errors="coerce")
    df["__pressure__"] = pd.to_numeric(df.iloc[:, pressure_i], errors="coerce")
    df["__time__"] = pd.to_datetime(df.iloc[:, time_i], errors="coerce") if time_i is not None else pd.NaT
    df = df.dropna(subset=["__distance__", "__length__", "__pressure__"]).reset_index(drop=True)
    if df.empty:
        raise ValueError("长表没有有效数据行")

    lengths = sorted(float(x) for x in df["__length__"].unique())
    n = len(lengths)
    if n_supports is not None and n != int(n_supports):
        raise ValueError(f"长表支架数 {n} 与配置 {n_supports} 不一致")
    if n < 2:
        spacing = float(support_spacing_m) if support_spacing_m is not None else None
        inferred = None
    else:
        diffs = np.diff(np.asarray(lengths, dtype=float))
        diffs = diffs[diffs > 0]
        inferred = round(float(np.median(diffs)), 3) if len(diffs) else None
        spacing = float(support_spacing_m) if support_spacing_m is not None else inferred
    if spacing is None:
        raise ValueError("长表无法推断支架间距，请提供 support_spacing_m")

    distances = sorted(float(x) for x in df["__distance__"].unique())
    pivot = df.pivot_table(index="__distance__", columns="__length__",
                           values="__pressure__", aggfunc="mean")
    pivot = pivot.reindex(index=distances, columns=lengths)
    values = pivot.to_numpy(dtype=float)
    cut_no = np.arange(1, len(distances) + 1, dtype=int)
    cut_time = []
    for d in distances:
        part = df[df["__distance__"] == d]["__time__"]
        stamp = part.dropna().iloc[0] if not part.dropna().empty else None
        cut_time.append(stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp is not None else None)
    face_length = round(max(lengths), 3) if lengths else None
    info = _history_info("long", cut_no, np.asarray(distances, dtype=float), cut_time,
                         values, support_spacing_m=spacing, face_length_m=face_length)
    if (inferred is not None and support_spacing_m is not None
            and abs(float(inferred) - float(support_spacing_m))
            > max(0.02, float(support_spacing_m) * 0.02)):
        info.issues.append({
            "level": "error", "code": "spacing_mismatch", "field": "support_spacing_m",
            "message": f"长表推断支架间距 {inferred:g} m 与工作面 {float(support_spacing_m):g} m 不一致",
        })
    return CutTable(cut_no=cut_no, distance_m=np.asarray(distances, dtype=float),
                    cut_time=cut_time, values=values), info


def load_history_file(path: str | Path, *, n_supports: int | None = None,
                      support_spacing_m: float | None = None,
                      sheet_name: int | str = 0) -> tuple[CutTable, HistoryInfo]:
    """读取宽表或长表，返回平台内部宽表 + 体检结果。"""
    raw = pd.read_excel(path, sheet_name=sheet_name, header=None)
    if raw.empty:
        raise ValueError("历史数据为空")
    return _load_frame(raw, 0, n_supports, support_spacing_m)


def _detect_sheet(sheets: dict) -> tuple[str, int] | None:
    """在工作簿里找第一张带宽表/长表表头的 sheet，返回 (sheet 名, 表头行号)。"""
    for name, frame in sheets.items():
        if frame is None or frame.empty:
            continue
        for i in range(min(10, len(frame))):
            values = {str(x).strip() for x in frame.iloc[i].tolist() if pd.notna(x)}
            if "相对刀数" in values or (
                    "工作面距离/m" in values and "工作面长度/m" in values):
                return str(name), i
    return None


def _load_frame(raw: pd.DataFrame, header_idx: int, n_supports: int | None,
                support_spacing_m: float | None) -> tuple[CutTable, HistoryInfo]:
    long_header = _find_header(raw, {"工作面距离/m", "工作面长度/m"})
    if long_header is not None:
        return _load_long(raw, long_header, n_supports, support_spacing_m)
    wide_header = _find_header(raw, {"相对刀数"})
    if wide_header is None:
        raise ValueError("历史数据缺少‘相对刀数’或长表列名")
    return _load_wide(raw, wide_header, n_supports, support_spacing_m)


def load_history_bytes(raw: bytes, *, n_supports: int | None = None,
                       support_spacing_m: float | None = None
                       ) -> tuple[CutTable, HistoryInfo, str, int]:
    """从内存字节读取上传的历史表，返回 (宽表, 体检结果, sheet 名, 表头行号-0基)。

    上传即入库之后不再保留 xlsx 运行副本，所以解析必须直接从请求体做，
    避免“写文件 → 再读回来”这一圈既慢又留下孤儿文件。
    """
    sheets = pd.read_excel(BytesIO(raw), sheet_name=None, header=None)
    if not sheets:
        raise ValueError("历史数据为空")
    found = _detect_sheet(sheets)
    if found is None:
        raise ValueError("未找到宽表或长表表头")
    sheet, header_idx = found
    table, info = _load_frame(sheets[sheet], header_idx, n_supports, support_spacing_m)
    return table, info, sheet, header_idx


def load_history(cfg: Config) -> CutTable:
    """兼容现有调用：只返回宽表；需要体检结果时用 load_history_file()。"""
    table, _ = load_history_file(cfg.path(cfg.face.history_xlsx),
                                 n_supports=int(cfg.face.n_supports),
                                 support_spacing_m=cfg.face.support_spacing_m)
    return table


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
    return clean(V, cfg), interval_hours(
        [c["cut_time"] for c in cuts],
        (getattr(cfg.face, "nominal_cut_minutes", 90.0) or 90.0) / 60.0), invalid_mask(V, cfg)


def interval_hours(cut_time: list, nominal_hours: float | None = None) -> np.ndarray:
    """每刀与上一刀的进刀间隔（小时）。

    缺失/非法时用**配置的名义单刀周期**，不再用中位数兜底：
    中位数会被停机与断采污染，等于把缺口在特征里抹平（见设计定稿 Q8）。
    """
    t = pd.to_datetime(pd.Series(cut_time), errors="coerce")
    dt = t.diff().dt.total_seconds().to_numpy() / 3600.0
    dt[~np.isfinite(dt) | (dt < 0)] = np.nan
    fallback = float(nominal_hours) if nominal_hours and nominal_hours > 0 else 1.5
    dt[np.isnan(dt)] = fallback
    return np.clip(dt, 0.0, 48.0)
