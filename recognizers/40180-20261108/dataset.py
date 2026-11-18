"""按面识别模型的数据集：从分钟证据 + 已确认刀构造判断窗口样本。

标签口径（方案 Q19）：
- 正例：已确认刀识别时间所在的判断窗口；
- 忽略：正例前后各 2 个窗口；
- 负例：确认范围内的其余窗口，但排除锚点跳号区间、检修窗口和有效率不足的窗口。

特征直接复用推理代码 ``pressure_features.features`` + ``spatial_features.add_features``，
不复制实现，保证训练与线上一致。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_WARMUP_BINS)
from .pressure_features import features
from .spatial_features import add_features

log = logging.getLogger("yyzj.recognizer.dataset")


def _parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def _window_key(dt: datetime, decision_minutes: int) -> datetime:
    minute = (dt.minute // decision_minutes) * decision_minutes
    return dt.replace(minute=minute, second=0, microsecond=0)


def _clean_series(raw, n: int, pmin: float, pmax: float) -> list[float | None]:
    out: list[float | None] = [None] * n
    for index in range(min(n, len(raw or []))):
        try:
            value = float(raw[index])
        except (TypeError, ValueError):
            continue
        out[index] = value if np.isfinite(value) and pmin < value < pmax else None
    return out


def _in_maintenance(dt: datetime, start_hour: int, end_hour: int) -> bool:
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= dt.hour < end_hour
    return dt.hour >= start_hour or dt.hour < end_hour


def _quality(snapshot: list[float | None], pmin: float, pmax: float) -> float:
    n = len(snapshot)
    if n == 0:
        return 0.0
    good = sum(1 for value in snapshot
               if value is not None and pmin < value < pmax)
    return good / n


@dataclass
class Dataset:
    X: np.ndarray
    y: np.ndarray
    times: list[datetime]
    feature_names: list[str]
    stats: dict = field(default_factory=dict)

    @property
    def positives(self) -> int:
        return int(self.y.sum()) if len(self.y) else 0

    @property
    def negatives(self) -> int:
        return int(len(self.y) - self.positives)


def _anchor_jump_intervals(cuts: list[dict]) -> list[tuple[datetime, datetime]]:
    """相邻两刀刀号跳号时，两刀之间的窗口含未识别刀，不能当负例。"""
    out = []
    ordered = sorted((c for c in cuts if c.get("cut_time")),
                     key=lambda c: int(c["cut_no"]))
    for prev, nxt in zip(ordered, ordered[1:]):
        if int(nxt["cut_no"]) - int(prev["cut_no"]) > 1:
            start, end = _parse_time(prev["cut_time"]), _parse_time(nxt["cut_time"])
            if start is not None and end is not None and end > start:
                out.append((start, end))
    return out


def build_dataset(cfg, db, *, decision_minutes: int | None = None,
                  warmup_bins: int = RECOGNIZER_WARMUP_BINS,
                  bins_window: int = RECOGNIZER_BINS_WINDOW,
                  valid_ratio_min: float | None = None) -> Dataset:
    """从面库构造训练集；没有可用数据时返回空 Dataset（由训练入口判门槛）。"""
    recognizer = cfg.recognizer
    if recognizer is None:
        raise RuntimeError(f"工作面 {cfg.face.id} 缺少识别配置")
    decision = int(decision_minutes or recognizer.decision_minutes or 5)
    pmin, pmax = float(recognizer.pressure_min), float(recognizer.pressure_max)
    fill = float(recognizer.fill_value)
    ratio_min = float(valid_ratio_min if valid_ratio_min is not None
                      else (recognizer.valid_ratio_min or 0.8))
    start_hour = int(recognizer.maintenance_start_hour)
    end_hour = int(recognizer.maintenance_end_hour)
    n = int(cfg.face.n_supports)

    state = db.get_numbering(cfg.face.id)
    until = (None if state.get("numbering_confirmed")
             else int(state.get("confirmed_until_cut") or 0))
    cuts = db.list_cuts(cfg.face.id, to_cut=until, limit=10 ** 9)
    cuts = [c for c in cuts if c.get("cut_time")]
    minutes = db.list_minutes(cfg.face.id, limit=10 ** 9)

    stats = {
        "windows": 0, "positives": 0, "negatives": 0, "ignored": 0,
        "excluded_anchor": 0, "excluded_maintenance": 0,
        "excluded_valid_ratio": 0, "missing_positive": 0,
        "confirmed_cuts": len(cuts), "minute_rows": len(minutes),
        "first_minute": None, "last_minute": None,
    }
    if not minutes or not cuts:
        return Dataset(np.zeros((0, 0), dtype=np.float32), np.zeros(0, dtype=int),
                       [], [], stats)

    # 每段连续分钟数据单独预热；断采超过一个判断周期就重新开始，避免空 bin 冲淡特征。
    segments: list[list[dict]] = []
    current: list[dict] = []
    last_dt: datetime | None = None
    max_gap = timedelta(minutes=decision)
    for row in minutes:
        dt = _parse_time(row.get("minute"))
        if dt is None:
            continue
        if last_dt is not None and dt - last_dt > max_gap:
            if current:
                segments.append(current)
            current = []
        current.append({"dt": dt, "left": row.get("left") or []})
        last_dt = dt
    if current:
        segments.append(current)

    xs: list[np.ndarray] = []
    times: list[datetime] = []
    qualities: list[float] = []

    for segment in segments:
        bins: list[list[float | None]] = []
        tick_times: list[datetime] = []
        tick_quality: list[float] = []
        for row in segment:
            dt = row["dt"]
            if dt.minute % decision != 0:
                continue
            snapshot = _clean_series(row["left"], n, pmin, pmax)
            bins.append(snapshot)
            tick_times.append(dt)
            tick_quality.append(_quality(snapshot, pmin, pmax))
        if len(bins) < warmup_bins:
            continue
        p = np.asarray([
            np.asarray([np.nan if v is None else v for v in snap], dtype=np.float32)
            for snap in bins
        ])
        base, names = features(p, pmin, pmax, fill)
        ext, extra_names, _ = add_features(p, pmin, pmax, fill)
        X = np.column_stack([base, ext]).astype(np.float32)
        nonempty = np.asarray([1 if any(v is not None for v in snap) else 0
                               for snap in bins], dtype=int)
        prefix = np.concatenate([[0], np.cumsum(nonempty)])
        for index in range(warmup_bins - 1, len(bins)):
            # 与推理一致：只看最近 bins_window 个窗口里的有效窗口数。
            lo = max(0, index - bins_window + 1)
            if int(prefix[index + 1] - prefix[lo]) < warmup_bins:
                continue
            xs.append(X[index])
            times.append(tick_times[index])
            qualities.append(tick_quality[index])
        feature_names = names + extra_names

    if not xs:
        return Dataset(np.zeros((0, 0), dtype=np.float32), np.zeros(0, dtype=int),
                       [], [], stats)

    X = np.vstack(xs)
    qualities_arr = np.asarray(qualities, dtype=float)
    stats["windows"] = len(times)
    stats["first_minute"] = times[0].strftime("%Y-%m-%d %H:%M:%S")
    stats["last_minute"] = times[-1].strftime("%Y-%m-%d %H:%M:%S")

    positive_keys = {_window_key(_parse_time(c["cut_time"]), decision)
                     for c in cuts if _parse_time(c["cut_time"]) is not None}
    # 只有落在实际构造出的窗口上的确认刀才算正例；预热/断采造成的缺失单独计数。
    index_by_time = {dt: i for i, dt in enumerate(times)}
    positive_idx = {index_by_time[key] for key in positive_keys if key in index_by_time}
    stats["positives"] = len(positive_idx)
    stats["missing_positive"] = len(positive_keys) - len(positive_idx)

    cut_times = [_parse_time(c["cut_time"]) for c in cuts]
    cut_times = [t for t in cut_times if t is not None]
    first_cut, last_cut = min(cut_times), max(cut_times)
    jump_intervals = _anchor_jump_intervals(cuts)

    ignored = set()
    for idx in positive_idx:
        for offset in range(-2, 3):
            if 0 <= idx + offset < len(times):
                ignored.add(idx + offset)

    labels = np.zeros(len(times), dtype=int)
    for idx in positive_idx:
        labels[idx] = 1
    keep = []
    for idx, dt in enumerate(times):
        if labels[idx]:
            keep.append(idx)
            continue
        if idx in ignored:
            stats["ignored"] += 1
            continue
        if dt < first_cut or dt > last_cut:
            stats["ignored"] += 1
            continue
        if _in_maintenance(dt, start_hour, end_hour):
            stats["excluded_maintenance"] += 1
            continue
        if qualities_arr[idx] < ratio_min:
            stats["excluded_valid_ratio"] += 1
            continue
        if any(start < dt < end for start, end in jump_intervals):
            stats["excluded_anchor"] += 1
            continue
        keep.append(idx)

    keep.sort()
    X = X[keep]
    y = labels[keep]
    kept_times = [times[i] for i in keep]
    stats["negative"] = int(len(y) - y.sum())
    stats["negatives"] = stats["negative"]
    stats["windows"] = len(y)
    stats["feature_count"] = int(X.shape[1])
    if pmax <= pmin:
        log.warning("face=%s 压力有效范围异常：%s–%s", cfg.face.id, pmin, pmax)
    return Dataset(X, y, kept_times, list(feature_names), stats)
