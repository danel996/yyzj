"""OPC 服务器时间与本地时钟的偏移。

`ServerStatus.CurrentTime`（i=2258）按 OPC UA 规范是 UTC；这里统一按 aware UTC 计算
`offset = opc_utc - local_utc`，展示时再转换到部署机本地时区。偏移只作为运行缓存，
不写入工作面 profile 或 config.toml。
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from yyzj.maintenance import clock_warning

from .client import is_connection_loss

log = logging.getLogger("yyzj.opcua")

STALE_SECONDS = 24 * 3600
SAVE_INTERVAL = 600.0
JUMP_SECONDS = 120.0       # 相邻两次同步偏移变化超过该秒数视为服务器时间跳变


class OpcClock:
    def __init__(self, path: str | os.PathLike, server_url: str):
        self.path = Path(path)
        self.server_url = str(server_url or "")
        self.offset_seconds: float | None = None
        self.synced_at: datetime | None = None
        self.opc_time: datetime | None = None
        self.source = "local"
        self.error: str | None = None
        self.jump: dict | None = None
        self._last_save = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if str(data.get("server_url") or "") != self.server_url:
                log.info("忽略旧 OPC 时钟缓存（server_url 已变化）：%s", self.path)
                return
            offset = float(data["offset_seconds"])
            synced = datetime.fromisoformat(str(data["synced_at"]))
            if synced.tzinfo is None:
                synced = synced.replace(tzinfo=timezone.utc)
            self.offset_seconds = offset
            self.synced_at = synced
            self.opc_time = synced + timedelta(seconds=offset)
            self.source = "cached"
        except Exception as exc:
            log.warning("读取 OPC 时钟缓存失败 %s：%s", self.path, exc)

    def _stale(self) -> bool:
        if self.synced_at is None:
            return False
        return (datetime.now(timezone.utc) - self.synced_at).total_seconds() > STALE_SECONDS

    def _save(self, force: bool = False) -> None:
        if self.offset_seconds is None or self.synced_at is None:
            return
        now = time.monotonic()
        if not force and now - self._last_save < SAVE_INTERVAL:
            return
        payload = {
            "version": 1,
            "server_url": self.server_url,
            "offset_seconds": round(float(self.offset_seconds), 3),
            "synced_at": self.synced_at.astimezone().isoformat(timespec="seconds"),
            "opc_time": self.opc_time.astimezone().isoformat(timespec="seconds") if self.opc_time else None,
            "local_time": self.synced_at.astimezone().isoformat(timespec="seconds"),
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(self.path.suffix + ".tmp")
            temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(temp, self.path)
            self._last_save = now
        except Exception as exc:
            log.warning("写入 OPC 时钟缓存失败 %s：%s", self.path, exc)

    async def sync(self, reader) -> None:
        """读取服务器时间并更新偏移；普通读取失败只记录，连接断开则抛回采集循环。"""
        try:
            value = await reader.read_server_time()
            if value is None:
                raise RuntimeError("OPC server 未返回 CurrentTime")
            if value.tzinfo is None:
                value = value.replace(tzinfo=timezone.utc)
            opc_utc = value.astimezone(timezone.utc)
            now_utc = datetime.now(timezone.utc)
            old = self.offset_seconds
            was_live = self.source == "opc"      # 缓存偏移可能很旧，只和本进程内的实时同步比较
            self.offset_seconds = (opc_utc - now_utc).total_seconds()
            # 相邻两次同步偏移正常只差网络延迟；突变说明服务器（或本机）时钟被校时/手动改过
            if was_live and old is not None and abs(self.offset_seconds - old) >= JUMP_SECONDS:
                self.jump = {"seconds": round(self.offset_seconds - old, 1),
                             "at": now_utc.astimezone().isoformat(timespec="seconds")}
            self.synced_at = now_utc
            self.opc_time = opc_utc
            self.source = "opc"
            self.error = None
            # 首次同步、偏移明显变化时立即落盘；日常按 10 分钟节流。
            if old is None or abs(self.offset_seconds - old) >= 5:
                self._save(force=True)
            else:
                self._save()
        except Exception as exc:
            self.error = str(exc)
            if self.offset_seconds is None:
                self.source = "local"
            else:
                self.source = "cached"
            # 连接断开时不能只记录错误：否则顶栏一直是“已连接”，
            # 弹层里却满是 client is disconnected。
            if is_connection_loss(exc):
                raise

    def take_jump(self) -> dict | None:
        """取走并清除最近一次检测到的时间跳变（秒，正为向前）；没有返回 None。"""
        jump, self.jump = self.jump, None
        return jump

    def now(self) -> tuple[datetime, str]:
        """返回估算的 OPC 本地时间与来源。"""
        now_utc = datetime.now(timezone.utc)
        if self.offset_seconds is None:
            return now_utc.astimezone(), "local"
        estimated = now_utc + timedelta(seconds=self.offset_seconds)
        return estimated.astimezone(), self.source

    def offset_suspect(self) -> bool:
        """偏移落在整小时附近（±5 分钟）且绝对值 ≥30 分钟 → 疑似时区错标。

        典型场景：OPC 服务器把本地时间当 UTC 上报，偏移约 -8 小时。此时若照常
        采集，`采集时间` 会整体偏移 8 小时，检修窗与 dt 特征全部错位，而且不会报错。
        这里返回 True 让采集循环暂停计刀，等人工确认。
        """
        if self.offset_seconds is None:
            return False
        value = float(self.offset_seconds)
        if abs(value) < 1800:
            return False
        hours = round(value / 3600.0)
        return abs(value - hours * 3600.0) <= 300.0

    def snapshot(self) -> dict:
        local = datetime.now().astimezone()
        opc = self.now()[0] if self.offset_seconds is not None else None
        stale = self._stale()
        warning = clock_warning(self.offset_seconds)
        if self.offset_seconds is None:
            warning = "未同步 OPC 时间，检修按本机时间判断，请校时"
        elif self.source == "cached" and stale:
            warning = "OPC 离线，使用上次同步时间"
        return {
            "local": local.isoformat(timespec="seconds"),
            "opc": opc.isoformat(timespec="seconds") if opc else None,
            "offset_seconds": round(self.offset_seconds, 3) if self.offset_seconds is not None else None,
            "source": self.source,
            "synced_at": self.synced_at.astimezone().isoformat(timespec="seconds") if self.synced_at else None,
            "stale": stale,
            "error": self.error,
            "warning": warning,
        }
