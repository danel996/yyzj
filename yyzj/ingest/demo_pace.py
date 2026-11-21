"""mock 演示面的出刀节奏：只填一个“演示出刀间隔”，其余参数由这里推算。

演示面（source.tag == "mock" 且 source.demo_cut_seconds > 0）：
- mock 每刀保持 demo_cut_seconds 秒（墙钟）；
- 采集周期 = 出刀间隔 ÷ POLLS_PER_CUT（逐刀快照识别器要求连续两次读到同一帧，
  每刀读 6 次留足余量），最低 0.2 秒；
- 业务时钟每读一次前进 time_step 秒，使相邻两刀的业务时间间隔 ≈ 目标间隔
  （默认取该面历史刀间隔的中位数；source.demo_interval_seconds 可覆盖）。
  算法（RF_LSTM / PB_HGB）把“距上一刀小时数”当特征，30 秒一刀若直接用墙钟时间，
  特征会远离训练分布；
- 业务时钟从“面库最后一刀 cut_time + 目标间隔”起步，第 401 刀与第 400 刀间隔也正常。

现场面（tag != mock）一律不走这里。
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta

POLLS_PER_CUT = 6
MIN_REFRESH_SECONDS = 0.2
CUT_SECONDS_MIN = 5.0
CUT_SECONDS_MAX = 600.0
# 历史不足两刀、算不出中位数时的兜底（40109 历史中位数即 4500 秒）
FALLBACK_INTERVAL_SECONDS = 4500.0
# mock 暴露的只读节点：当前帧在原表里的刀号（serve 用来核对 mock 进度与面刀号）
CUT_INDEX_NODE = "demo/cut_index"
# mock 的开始指令节点（可写）：serve 在演示面进入大屏时写入“从原表第几刀开始”和出刀间隔；
# mock 收到前一直等待，不出刀
START_CUT_NODE = "demo/start_cut"
HOLD_SECONDS_NODE = "demo/hold_seconds"
# mock 的“重新演示”指令节点（可写，Int32 递增计数器）：服务端每次复位把值 +1，
# mock 在等待/回放/已放完时轮询，收到变化就清空回放并回到 waiting。
RESET_NODE = "demo/reset"
# mock 的状态节点（只读，字符串）：waiting / running / finished / out_of_range
STATE_NODE = "demo/state"
STATE_LABELS = {
    "waiting": "等待开始",
    "running": "回放中",
    "paused": "已暂停（等待标定）",
    "finished": "已放完",
    "out_of_range": "起始刀超出回放范围",
}


def node_id(name: str, namespace_index: int) -> str:
    return f"ns={int(namespace_index)};s={name}"


def cut_index_node_id(namespace_index: int) -> str:
    return node_id(CUT_INDEX_NODE, namespace_index)


def demo_cut_seconds(source) -> float:
    """演示出刀间隔；非演示面返回 0。"""
    if str(getattr(source, "tag", "") or "") != "mock":
        return 0.0
    try:
        value = float(getattr(source, "demo_cut_seconds", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def is_demo(source) -> bool:
    return demo_cut_seconds(source) > 0


def refresh_for(cut_seconds: float) -> float:
    """按出刀间隔推算采集周期。"""
    return round(max(MIN_REFRESH_SECONDS, float(cut_seconds) / POLLS_PER_CUT), 3)


def median_interval_seconds(cut_times: list) -> float | None:
    """相邻刀时间差（秒）的中位数；只统计正间隔，不足两刀返回 None。"""
    stamps = []
    for value in cut_times:
        try:
            stamps.append(datetime.fromisoformat(str(value)))
        except (TypeError, ValueError):
            continue
    gaps = [(b - a).total_seconds() for a, b in zip(stamps, stamps[1:])]
    gaps = [g for g in gaps if g > 0]
    return float(statistics.median(gaps)) if gaps else None


def target_interval_seconds(source, cut_times: list) -> float:
    """业务刀间隔目标：面配置覆盖 > 历史中位数 > 兜底值。"""
    try:
        override = float(getattr(source, "demo_interval_seconds", 0.0) or 0.0)
    except (TypeError, ValueError):
        override = 0.0
    if override > 0:
        return override
    return median_interval_seconds(cut_times) or FALLBACK_INTERVAL_SECONDS


def time_step_for(cut_seconds: float, refresh_seconds: float, interval_seconds: float) -> float:
    """每次读取业务时钟前进的秒数：一刀读 cut/refresh 次，累计正好一个目标间隔。"""
    return float(interval_seconds) * float(refresh_seconds) / float(cut_seconds)


def clock_start(cut_times: list, interval_seconds: float) -> datetime | None:
    """业务时钟起点：面库最后一刀 + 目标间隔；库里没有可解析的刀时返回 None。"""
    for value in reversed(cut_times):
        try:
            last = datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            continue
        return (last + timedelta(seconds=float(interval_seconds))).replace(microsecond=0)
    return None


def plan(source, cut_times: list) -> dict | None:
    """演示面的完整节奏；非演示面返回 None。"""
    cut = demo_cut_seconds(source)
    if cut <= 0:
        return None
    refresh = refresh_for(cut)
    interval = target_interval_seconds(source, cut_times)
    return {
        "cut_seconds": cut,
        "refresh_seconds": refresh,
        "interval_seconds": interval,
        "time_step_seconds": time_step_for(cut, refresh, interval),
        "clock_start": clock_start(cut_times, interval),
    }
