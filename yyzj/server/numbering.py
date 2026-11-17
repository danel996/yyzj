"""刀号锚点：时间估算与缺口口径。

刀号本身永远来自识别事件；这里只做两件事：
1. 给操作员一个“距上一刀过了多久、大概漏了几刀”的提示（只提示，不做默认值）；
2. 把锚点跳过的刀数换算成 opc_gaps.confirmed_missing 的备注。

时间估算永远不可靠（40109 实测每天 2~16 刀），所以这里从不返回“确定值”，
只返回区间，由操作员决定是否采用。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta

from yyzj.maintenance import in_maintenance

NOMINAL_CUT_MINUTES = 90.0


def _maintenance_overlap(start: datetime, end: datetime, start_hour: int, end_hour: int) -> float:
    """[start, end] 与检修窗口重叠的小时数；start==end 视为不检修。"""
    start_hour, end_hour = int(start_hour), int(end_hour)
    if start_hour == end_hour or end <= start:
        return 0.0
    total = 0.0
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    last_day = end.replace(hour=0, minute=0, second=0, microsecond=0)
    while day <= last_day:
        if start_hour < end_hour:
            win_start = day.replace(hour=start_hour)
            win_end = day.replace(hour=end_hour)
        else:
            win_start = day.replace(hour=start_hour)
            win_end = day.replace(hour=end_hour) + timedelta(days=1)
        lo = max(start, win_start)
        hi = min(end, win_end)
        if hi > lo:
            total += (hi - lo).total_seconds() / 3600.0
        day += timedelta(days=1)
    return total


def production_hours(start: datetime, end: datetime, start_hour: int, end_hour: int,
                     clamp_days: float = 60.0) -> float:
    """两个时刻之间“非检修”的小时数；超过 clamp_days 的间隔按 clamp_days 截断。"""
    if end <= start:
        return 0.0
    if (end - start) > timedelta(days=clamp_days):
        start = end - timedelta(days=clamp_days)
    total = (end - start).total_seconds() / 3600.0
    return max(0.0, round(total - _maintenance_overlap(start, end, start_hour, end_hour), 3))


def estimate_missed(last_cut_time: datetime | None, now: datetime, *,
                    start_hour: int, end_hour: int,
                    nominal_minutes: float = NOMINAL_CUT_MINUTES) -> dict:
    """按历史节奏估计“上一刀之后大概漏了几刀”，返回区间而不是确定值。"""
    nominal = float(nominal_minutes or NOMINAL_CUT_MINUTES)
    if nominal <= 0:
        nominal = NOMINAL_CUT_MINUTES
    if last_cut_time is None:
        return {"hours": None, "production_hours": None, "nominal_minutes": nominal,
                "missed": 0, "missed_min": 0, "missed_max": 0, "maintenance_now": False}
    prod = production_hours(last_cut_time, now, start_hour, end_hour)
    raw = prod * 60.0 / nominal
    missed = int(round(raw))
    return {
        "hours": round((now - last_cut_time).total_seconds() / 3600.0, 2),
        "production_hours": prod,
        "nominal_minutes": nominal,
        "missed": missed,
        "missed_min": max(0, int(math.floor(raw))),
        "missed_max": max(0, int(math.ceil(raw))),
        "maintenance_now": in_maintenance(now, start_hour, end_hour),
    }


def parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
