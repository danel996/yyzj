"""WebSocket 连接管理：每个客户端一个有界队列，满了丢最旧消息，慢客户端不阻塞其他客户端。"""
from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime

from fastapi import WebSocket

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
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    @property
    def count(self) -> int:
        return len(self.clients)
