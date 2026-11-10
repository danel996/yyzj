"""WebSocket 连接管理：每个客户端一个有界队列，满了丢最旧消息，慢客户端不阻塞其他客户端。"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import time
from datetime import datetime

from fastapi import WebSocket

log = logging.getLogger("yyzj.hub")
QUEUE_SIZE = 100


def _clean(o):
    """NaN/inf → None，保证输出合法 JSON。"""
    if isinstance(o, float):
        return None if math.isnan(o) or math.isinf(o) else o
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def message(type_: str, data) -> str:
    return json.dumps({"type": type_, "ts": datetime.now().isoformat(timespec="seconds"), "data": _clean(data)},
                      ensure_ascii=False)


class Hub:
    def __init__(self):
        self.clients: dict[WebSocket, asyncio.Queue] = {}
        # 丢弃计数用于判断“卡顿后集中推送”是否由慢客户端/发送阻塞造成
        self.dropped = 0
        self._last_drop_log = 0.0

    def add(self, ws: WebSocket) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(QUEUE_SIZE)
        self.clients[ws] = q
        return q

    def remove(self, ws: WebSocket):
        self.clients.pop(ws, None)

    def publish(self, type_: str, data):
        msg = message(type_, data)
        for q in self.clients.values():
            if q.full():
                try:
                    q.get_nowait()
                    self.dropped += 1
                except asyncio.QueueEmpty:
                    pass
                # 每个客户端队列只在 10 秒内提示一次，避免慢客户端把日志刷满
                now = time.monotonic()
                if now - self._last_drop_log >= 10:
                    self._last_drop_log = now
                    log.warning("WebSocket 队列已满，已丢弃最旧消息（累计丢弃 %d 条，在线客户端 %d）",
                                self.dropped, self.count)
            q.put_nowait(msg)

    @property
    def count(self) -> int:
        return len(self.clients)
