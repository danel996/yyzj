"""检修窗口与 OPC 时钟的共享规则。

这里只放纯函数，方便单元测试；OPC 采集循环、识别内核和状态接口共用同一套判断，
避免两边对“检修”理解不一致。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone


def in_maintenance(now: datetime, start_hour: int, end_hour: int) -> bool:
    """左闭右开；start == end 表示关闭；支持跨零点（如 22–6）。"""
    start = int(start_hour)
    end = int(end_hour)
    if start == end:
        return False
    if start < end:
        return start <= now.hour < end
    return now.hour >= start or now.hour < end


def next_maintenance_start(now: datetime, start_hour: int, end_hour: int) -> datetime | None:
    """返回 now 之后最近一次检修开始时刻；0/0 表示不启用，返回 None。"""
    start = int(start_hour)
    end = int(end_hour)
    if start == end:
        return None
    candidate = now.replace(hour=start, minute=0, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def next_maintenance_end(now: datetime, start_hour: int, end_hour: int) -> datetime | None:
    """返回当前窗口的结束时刻；不在窗口内时返回下一次窗口的结束时刻。"""
    start = int(start_hour)
    end = int(end_hour)
    if start == end:
        return None
    if in_maintenance(now, start, end):
        candidate = now.replace(hour=end, minute=0, second=0, microsecond=0)
        if start < end:
            return candidate
        # 跨零点：now 在 [start, 24) 时结束在明天；在 [0, end) 时结束在今天。
        if now.hour >= start:
            return candidate + timedelta(days=1)
        return candidate
    start_at = next_maintenance_start(now, start, end)
    if start_at is None:
        return None
    end_at = start_at.replace(hour=end, minute=0, second=0, microsecond=0)
    if start > end:
        end_at += timedelta(days=1)
    return end_at


def clock_warning(offset_seconds: float | None) -> str | None:
    """把时钟偏差翻译成前端可展示的警告。

    偏差接近整数小时时优先提示“疑似时区不一致”，不要只显示一个 8 小时的数字。
    """
    if offset_seconds is None:
        return None
    value = float(offset_seconds)
    if abs(value) < 60:
        return None
    hours = round(value / 3600.0)
    if abs(value) >= 1800 and abs(value - hours * 3600) <= 300:
        return f"OPC 与本地相差约 {abs(hours)} 小时，疑似时区不一致；请确认 OPC server 时区/校时"
    direction = "快" if value > 0 else "慢"
    return f"OPC 时间比本地{direction} {abs(value):.0f} 秒，请校时"


def utc_now() -> datetime:
    """当前 UTC 时间（aware），统一供时钟计算使用。"""
    return datetime.now(timezone.utc)
