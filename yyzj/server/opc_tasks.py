"""按工作面管理 OPC UA 采集任务。

- ``all`` 模式：启动时连接所有工作面，各自独立重连；
- ``active`` 模式：只连接当前工作面；切换时停止旧任务、启动新任务。
"""
from __future__ import annotations

import asyncio
import contextlib
import logging

log = logging.getLogger("yyzj")


class OpcBusy(RuntimeError):
    """采集任务正在处理数据，无法在限定时间内安全停止。"""


class OpcTasks:
    def __init__(self, registry, hub, publish, run, loop_fn=None):
        self.registry = registry
        self.hub = hub
        self.publish = publish
        self.run = run
        # 仅测试注入；生产使用内置 opcua_face_loop。
        self.loop_fn = loop_fn
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()
        self.stop_timeout = 10.0           # 等采集线程结束的最长秒数（测试可调小）

    def active_ids(self) -> list[str]:
        return [fid for fid, task in self._tasks.items() if not task.done()]

    def is_running(self, face_id: str) -> bool:
        task = self._tasks.get(face_id)
        return task is not None and not task.done()

    async def start(self, face_id: str) -> None:
        task = self._tasks.get(face_id)
        if task is not None and not task.done():
            return
        loop_fn = self.loop_fn
        if loop_fn is None:
            from yyzj.ingest.opcua.loop import opcua_face_loop
            loop_fn = opcua_face_loop

        rt = self.registry.get(face_id)
        source = getattr(getattr(rt, "cfg", None), "source", None)
        if source is not None and (not bool(getattr(source, "configured", True))
                                   or not bool(getattr(source, "enabled", True))):
            rt.opc_update(task_running=False, connected=False, startup_ok=True,
                          startup_error=None, last_error=None, last_error_at=None)
            event = getattr(rt, "startup_event", None)
            if event is not None:
                event.set()
            return
        event = getattr(rt, "startup_event", None)
        if event is not None:
            event.clear()
        self._tasks[face_id] = asyncio.create_task(
            loop_fn(rt, self.registry, self.hub, self.publish, self.run))

    async def stop(self, face_id: str, *, strict: bool = False) -> None:
        """停止该面 OPC 任务。

        strict=True 用于删除/重置工作面：等不到采集线程结束就抛 OpcBusy（任务保持运行、
        原状不变），而不是硬取消后继续删目录——被取消的任务背后线程还在写 state，
        会把刚删掉的目录重新建出来，之后同名新面会继承旧 state。
        """
        task = self._tasks.pop(face_id, None)
        if task is None:
            return
        rt = self.registry.get(face_id)
        lock = getattr(rt, "ingest_lock", None)
        acquired = False
        if lock is not None:
            # 等当前 recognizer.ingest 线程结束再 cancel，避免旧线程在新任务启动后
            # 继续写 state。ingest 在线程中执行，单靠 task.cancel() 停不下来。
            try:
                await asyncio.wait_for(lock.acquire(), timeout=self.stop_timeout)
                acquired = True
            except asyncio.TimeoutError:
                if strict:
                    self._tasks[face_id] = task
                    raise OpcBusy(f"工作面 {face_id} 的采集任务仍在处理数据") from None
                log.warning("face=%s OPC 停止等待 ingest 超时，仍继续取消任务", face_id)
        try:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        finally:
            if acquired:
                lock.release()

    async def restart(self, face_id: str) -> dict:
        """停止并重新启动该面 OPC 任务；等待识别内核初始化握手。"""
        rt = self.registry.get(face_id)
        event = getattr(rt, "startup_event", None)
        async with self._lock:
            await self.stop(face_id)
            if event is not None:
                event.clear()
            await self.start(face_id)
        if event is not None:
            try:
                await asyncio.wait_for(event.wait(), timeout=30.0)
            except asyncio.TimeoutError:
                return {"restarted": True, "connected": False, "error": "识别内核初始化超时"}
        snap = rt.opc_snapshot() if hasattr(rt, "opc_snapshot") else {}
        error = snap.get("startup_error") or snap.get("last_error")
        return {
            "restarted": True,
            "connected": bool(snap.get("connected")),
            "error": error,
            "startup_ok": snap.get("startup_ok"),
        }

    async def reconnect(self, face_id: str) -> dict:
        """让该面 OPC 循环立即重连；不重启识别内核。"""
        rt = self.registry.get(face_id)
        if not self.is_running(face_id):
            await self.start(face_id)
            return {"requested": True, "started": True}
        event = getattr(rt, "reconnect_event", None)
        if event is not None:
            event.set()
        return {"requested": True, "started": False}

    async def start_all(self, face_ids: list[str]) -> None:
        for face_id in face_ids:
            await self.start(face_id)

    async def activate(self, face_id: str) -> list[str]:
        """只保留指定工作面的 OPC 连接；返回当前仍在运行的面。"""
        async with self._lock:
            for fid in list(self._tasks):
                if fid != face_id:
                    await self.stop(fid)
            await self.start(face_id)
            return self.active_ids()

    async def stop_all(self, *, strict: bool = False) -> None:
        async with self._lock:
            stopped: list[str] = []
            try:
                for fid in list(self._tasks):
                    await self.stop(fid, strict=strict)
                    stopped.append(fid)
            except OpcBusy:
                # 只停了一部分：把已停的面重新拉起，保持原状后再报错
                for fid in stopped:
                    await self.start(fid)
                raise
