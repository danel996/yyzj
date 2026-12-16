"""刀号标定辅助热力图：把原始分钟证据（opc_minutes）聚合成“时间 × 支架号”的压力矩阵。

横轴是时间片，纵轴是支架号，格子取该时间片内的**最小值**：降柱移架时压力瞬间掉下去，
取平均会把这一下抹平，取最小值才能让移架轨迹（蓝/白色）在图上连成往返线。
窗口越长时间片越粗，保证列数不超过 MAX_COLUMNS，避免一次回传几十万个数。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

# 时间片候选（分钟）；默认 5 分钟，与识别器判断周期一致
BIN_CHOICES = (5, 10, 15, 20, 30, 60)
MAX_COLUMNS = 600
MAX_HOURS = 7 * 24
DEFAULT_HOURS = 48
# 有效压力范围（MPa）：-1、空值、超量程都不参与取最小值
VALID_MIN, VALID_MAX = 0.0, 100.0
# 低于该值视为移架/未初撑，与配置 clean.min_valid_mpa 同一口径（接口会传入实际配置值）。
# 一个时间片里**所有**读数都低于它，说明整面没有正常压力（现场停机、网关给 0 等），
# 这种片子按 0–5 MPa 画成白色会糊成一大片白墙，看起来像渲染故障；改由前端画成
# “停机/无有效读数”灰带，并在提示里写清楚。
DEFAULT_LOW_MPA = 5.0

FMT = "%Y-%m-%d %H:%M:%S"


def parse_time(text) -> datetime | None:
    s = str(text or "").strip().replace("T", " ")
    if not s:
        return None
    for fmt in (FMT, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:19] if fmt == FMT else s, fmt)
        except ValueError:
            continue
    return None


def normalize_backfill(items: list[dict], n_supports: int) -> list[dict]:
    """校验补录的分钟证据并归一到 FMT；非法输入抛 ValueError。

    left/right 按支架号 1..n 顺序，允许 None；NaN/Infinity 拒绝。
    """
    rows: list[dict] = []
    for item in items or []:
        moment = parse_time(item.get("minute"))
        if moment is None:
            raise ValueError(f"分钟时间格式无法识别：{item.get('minute')}")
        stamp = moment.replace(second=0, microsecond=0).strftime(FMT)
        left = item.get("left") or []
        right = item.get("right") or []
        if len(left) != n_supports or len(right) != n_supports:
            raise ValueError(f"第 {stamp} 分钟左右数组需各 {n_supports} 个值")
        for side, values in (("left", left), ("right", right)):
            for v in values:
                if v is not None and not math.isfinite(float(v)):
                    raise ValueError(f"第 {stamp} 分钟 {side} 含非法数值")
        rows.append({"minute": stamp, "left": list(left), "right": list(right)})
    return rows


def pick_bin_minutes(span_minutes: float) -> int:
    """最小的候选时间片，使列数不超过 MAX_COLUMNS。"""
    for step in BIN_CHOICES:
        if span_minutes / step <= MAX_COLUMNS:
            return step
    return BIN_CHOICES[-1]


def _floor(t: datetime, step: int) -> datetime:
    """按当天零点对齐到时间片起点。"""
    minutes = t.hour * 60 + t.minute
    base = t.replace(hour=0, minute=0, second=0, microsecond=0)
    return base + timedelta(minutes=minutes - minutes % step)


def _valid(raw) -> float | None:
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if v != v or v < VALID_MIN or v > VALID_MAX:
        return None
    return v


def _ranges(flags: list[bool]) -> list[dict]:
    """把布尔序列压成连续区间 [{from, to}]（时间片下标，闭区间）。"""
    out: list[dict] = []
    start = -1
    for i, flag in enumerate(flags):
        if flag and start < 0:
            start = i
        elif not flag and start >= 0:
            out.append({"from": start, "to": i - 1})
            start = -1
    if start >= 0:
        out.append({"from": start, "to": len(flags) - 1})
    return out


def build_heatmap(rows: list[dict], *, start: datetime, end: datetime, n_supports: int,
                  side: str = "left", cuts: list[dict] | None = None,
                  anchors: list[dict] | None = None,
                  corrections: list[dict] | None = None,
                  low_mpa: float = DEFAULT_LOW_MPA) -> dict:
    """rows 为 list_minutes 的结果（minute/left/right）；cuts 含 cut_no/cut_time/distance_m；
    anchors 是标定跳号记录（at/from_cut/to_cut）。返回可直接给前端画图的结构。"""
    span = max(1.0, (end - start).total_seconds() / 60.0)
    step = pick_bin_minutes(span)
    first = _floor(start, step)
    n_bins = max(1, int(math.floor((end - first).total_seconds() / 60.0 / step)) + 1)
    times = [(first + timedelta(minutes=i * step)).strftime(FMT) for i in range(n_bins)]
    n = int(n_supports)
    values: list[list[float | None]] = [[None] * n for _ in range(n_bins)]
    minute_count = 0

    def bin_index(t: datetime | None) -> int | None:
        if t is None or t < first:
            return None
        i = int((t - first).total_seconds() // 60 // step)
        return i if 0 <= i < n_bins else None

    for row in rows:
        i = bin_index(parse_time(row.get("minute")))
        if i is None:
            continue
        minute_count += 1
        arr = row.get(side) or []
        col = values[i]
        for j in range(min(n, len(arr))):
            v = _valid(arr[j])
            if v is not None and (col[j] is None or v < col[j]):
                col[j] = v
    for col in values:
        for j, v in enumerate(col):
            if v is not None:
                col[j] = round(v, 1)

    # 整片没有正常压力（最高值都低于 low_mpa）= 停机/无有效读数，不当作 0–5 MPa 的
    # 移架低压画成白格；整片一个读数都没有 = 未采集（时间轴上留空洞）。
    has_value = [any(v is not None for v in col) for col in values]
    stalled = [i for i, col in enumerate(values)
               if has_value[i] and max(v for v in col if v is not None) < float(low_mpa)]
    interruptions = _ranges([not flag for flag in has_value])

    cut_marks = []
    for cut in cuts or []:
        i = bin_index(parse_time(cut.get("cut_time")))
        if i is None:
            continue
        cut_marks.append({"cut_no": int(cut["cut_no"]), "cut_time": cut.get("cut_time"),
                          "distance_m": cut.get("distance_m"), "bin": i})
    anchor_marks = []
    for item in anchors or []:
        i = bin_index(parse_time(item.get("at")))
        if i is None:
            continue
        anchor_marks.append({"at": item.get("at"), "from_cut": item.get("from_cut"),
                             "to_cut": item.get("to_cut"), "bin": i})
    correction_marks = []
    correction_times = [parse_time(item.get("time")) for item in corrections or []]
    correction_times = [moment for moment in correction_times if moment is not None]
    for item in corrections or []:
        moment = parse_time(item.get("time"))
        if moment is None or not start <= moment <= end:
            continue
        i = bin_index(moment)
        if i is not None:
            correction_marks.append({"time": moment.strftime(FMT), "count": int(item["count"]), "bin": i})

    return {
        "side": side,
        "bin_minutes": step,
        "start": start.strftime(FMT),
        "end": end.strftime(FMT),
        "n_supports": n,
        "times": times,
        "values": values,
        "minute_count": minute_count,
        # 有数据的分钟占窗口分钟数的比例；前端低于阈值时提示“分钟数据不足”
        "coverage": round(min(1.0, minute_count / span), 4),
        # 停机/无有效读数的时间片下标（整片压力都低于 low_mpa），以及整片无读数的区间
        "low_mpa": float(low_mpa),
        "stalled": stalled,
        "interruptions": interruptions,
        "cuts": cut_marks,
        "anchors": anchor_marks,
        "corrections": correction_marks,
        # 完整校正范围不随图的时间窗口裁剪，用于替换区间内旧识别线。
        "correction_range": ({"start": min(correction_times).strftime(FMT),
                              "end": max(correction_times).strftime(FMT)} if correction_times else None),
    }
