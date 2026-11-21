"""多工作面运行时：每个工作面独立的 Config/Db/Service/数据源。"""
from __future__ import annotations

import asyncio
import copy
import threading
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

from algorithms.registry import ALGORITHM_SPECS
from yyzj.config import Config
from yyzj.core.algorithms import enabled_algorithms
from yyzj.maintenance import (clock_warning, in_maintenance, next_maintenance_end,
                              next_maintenance_start)
from yyzj.server.service import Service
from yyzj.storage.db import Db


@dataclass
class FaceRuntime:
    face_id: str
    cfg: Config
    db: Db
    svc: Service
    source: object | None = None
    # OPC UA 采集循环写入的运行时状态：connected / last_read_at / last_error...
    opc: dict = field(default_factory=dict)
    opc_lock: threading.Lock = field(default_factory=threading.Lock)
    # 检修手动覆盖：mode=auto|resume，until=下一次检修开始（ISO 字符串）。
    maintenance: dict = field(default_factory=lambda: {"mode": "auto", "until": None})
    # 暂停等待唤醒；手动 resume/auto 时由 API 设置。
    maintenance_event: asyncio.Event = field(default_factory=asyncio.Event)
    # 手动“重连 OPC”：唤醒采集循环的等待，立即重新连接。
    reconnect_event: asyncio.Event = field(default_factory=asyncio.Event)
    # 识别内核初始化完成（成功或失败）后设置；restart 用它做握手。
    startup_event: asyncio.Event = field(default_factory=asyncio.Event)
    # 保证 restart/stop 不会和正在执行的 recognizer.ingest 线程重叠。
    ingest_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # 运行中的切刀识别内核；锚点接口需要直接改它的“下一刀编号”。
    recognizer: object | None = None
    # 启用了新的按面识别模型：OPC 循环在下一个判断周期边界重建识别服务。
    recognizer_reload: threading.Event = field(default_factory=threading.Event)
    # 锚点/回溯重编号与采集循环互斥（ingest_lock 之外再包一层，避免读-改-写交叉）。
    numbering_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # 运行时加载的配置版本；与数据库 revision 不一致时提示“待重启/待应用”。
    revision: int = 0

    def opc_update(self, **changes) -> None:
        with self.opc_lock:
            self.opc.update(changes)

    def opc_snapshot(self) -> dict:
        with self.opc_lock:
            return dict(self.opc)

    def maintenance_snapshot(self) -> dict:
        with self.opc_lock:
            mode = str(self.maintenance.get("mode") or "auto")
            until = self.maintenance.get("until")
            paused = bool(self.opc.get("maintenance_paused"))
        return {"mode": mode, "until": until, "paused": paused}

    def opc_status(self) -> dict:
        """给前端顶栏的 OPC 概况：静态来源信息 + 采集循环的实时状态。"""
        src = self.cfg.source
        n = int(self.cfg.face.n_supports)
        points = [str(p) for p in (src.points or [])]
        url = str(src.url or "")
        parsed = urlparse(url)
        try:
            port = parsed.port
        except ValueError:
            port = None
        runtime_state = self.opc_snapshot()
        rec = self.cfg.recognizer
        start_hour = int(getattr(rec, "maintenance_start_hour", 0) or 0) if rec else 0
        end_hour = int(getattr(rec, "maintenance_end_hour", 0) or 0) if rec else 0
        enabled = bool(rec) and start_hour != end_hour
        clock = runtime_state.get("clock")
        if not isinstance(clock, dict):
            local = datetime.now().astimezone()
            clock = {
                "local": local.isoformat(timespec="seconds"),
                "opc": None,
                "offset_seconds": None,
                "source": "local",
                "synced_at": None,
                "stale": False,
                "error": None,
                "warning": "未同步 OPC 时间，检修按本机时间判断，请校时",
            }
        clock = dict(clock)
        if not clock.get("warning"):
            if clock.get("source") == "local" or clock.get("offset_seconds") is None:
                clock["warning"] = "未同步 OPC 时间，检修按本机时间判断，请校时"
            elif clock.get("source") == "cached" and clock.get("stale"):
                clock["warning"] = "OPC 离线，使用上次同步时间"
            else:
                clock["warning"] = clock_warning(clock.get("offset_seconds"))
        now_local = datetime.now().astimezone()
        raw_now = clock.get("opc") or clock.get("local")
        if raw_now:
            try:
                now_local = datetime.fromisoformat(str(raw_now))
                if now_local.tzinfo is None:
                    now_local = now_local.astimezone()
            except ValueError:
                pass
        paused = bool(runtime_state.get("maintenance_paused"))
        maintenance = self.maintenance_snapshot()
        return {
            "face_id": self.face_id,
            "name": self.cfg.face.name or self.face_id,
            "connected": bool(runtime_state.get("connected")),
            "task_running": bool(runtime_state.get("task_running")),
            "url": url,
            "host": parsed.hostname or "",
            "port": port,
            "source_type": src.type,
            "tag": src.tag,
            "refresh_seconds": float(src.refresh_seconds),
            "device_type": "液压支架",
            "device_count": n,
            "points": points,
            "point_count": len(points),
            "tag_count": n * len(points),
            "last_read_at": runtime_state.get("last_read_at"),
            "last_error": runtime_state.get("last_error"),
            "last_error_at": runtime_state.get("last_error_at"),
            # 识别器判刀异常（插件代码/模型问题）：与 OPC 连接错误分开显示，
            # 避免像 2026-11-21 那样把“判刀函数抛错”误读成网络故障
            "recognizer_error": runtime_state.get("recognizer_error") or None,
            "paused_at": runtime_state.get("paused_at"),
            "maintenance": {
                "enabled": enabled,
                "start_hour": start_hour,
                "end_hour": end_hour,
                "in_window": bool(enabled and in_maintenance(now_local, start_hour, end_hour)),
                "paused": paused,
                "manual_resume": maintenance["mode"] == "resume",
                "override_until": maintenance["until"],
                "next_start": (
                    next_maintenance_start(now_local, start_hour, end_hour).isoformat(timespec="seconds")
                    if enabled else None
                ),
                "next_resume": (
                    next_maintenance_end(now_local, start_hour, end_hour).isoformat(timespec="seconds")
                    if enabled and paused else None
                ),
            },
            "clock": clock,
            # mock 演示面的节奏与进度核对（cut_seconds / interval_seconds / mock_cut / mismatch）；
            # 非演示面或采集任务未启动时为 None
            "demo": runtime_state.get("demo") or None,
        }


class FaceRegistry:
    """按 profile 创建并缓存所有工作面的运行时。

    首版在启动时一次性创建全部工作面；工作面数量预期为 2–5 个。
    """

    def __init__(self, cfg: Config, source_override=None, no_ingest: bool = False):
        self.cfg = cfg
        self.no_ingest = no_ingest
        self.default_face = cfg.app.default_face or (cfg.face_ids[0] if cfg.face_ids else "")
        self._faces: dict[str, FaceRuntime] = {}
        for face_id in cfg.face_ids:
            face_cfg = cfg.for_face(face_id)
            db = Db(face_cfg.db_path)
            # 生产路径由 server/app.py 的 opcua_face_loop 采集；source_override
            # 只用于测试注入。
            source = None
            if not no_ingest and source_override is not None and face_id == self.default_face:
                source = source_override
            profile = cfg.faces.get(face_id)
            self._faces[face_id] = FaceRuntime(
                face_id=face_id, cfg=face_cfg, db=db,
                svc=Service(face_cfg, db, source), source=source,
                revision=int(getattr(profile, "revision", 0) or 0),
            )

    @property
    def face_ids(self) -> list[str]:
        return list(self._faces)

    def resolve(self, face_id: str | None) -> str:
        """空值取默认面；未知面抛 KeyError。"""
        fid = face_id or self.default_face
        if not fid and self._faces:
            fid = next(iter(self._faces))
        if fid not in self._faces:
            raise KeyError(fid)
        return fid

    def get(self, face_id: str | None = None) -> FaceRuntime:
        return self._faces[self.resolve(face_id)]

    @property
    def default(self) -> FaceRuntime:
        if not self.default_face and self._faces:
            self.default_face = next(iter(self._faces))
        if self.default_face not in self._faces:
            raise KeyError(self.default_face or "<no faces>")
        return self._faces[self.default_face]

    def default_or_none(self) -> FaceRuntime | None:
        return self.default if self._faces else None

    def all(self) -> list[FaceRuntime]:
        return list(self._faces.values())

    def info(self) -> list[dict]:
        return [{"id": rt.face_id,
                 "name": rt.cfg.face.name or rt.face_id,
                 "n_supports": int(rt.cfg.face.n_supports),
                 "support_spacing_m": rt.cfg.face.support_spacing_m,
                 "step_m": float(rt.cfg.face.step_m),
                 "algorithms": enabled_algorithms(rt.cfg),
                 "onboarding": getattr(self.cfg.faces.get(rt.face_id), "onboarding", "draft"),
                 "ready": getattr(self.cfg.faces.get(rt.face_id), "onboarding", "draft") == "ready",
                 "default": rt.face_id == self.default_face}
                for rt in self._faces.values()]

    def apply_profile(self, face_id: str, profile, revision: int | None = None) -> None:
        """原地更新运行时 profile；不替换 Config 对象，保证 Service.cfg 同步。

        只允许非结构性字段；调用方（profile API）负责校验 id/n_supports 未变。
        """
        rt = self.get(face_id)
        rt.cfg.face = copy.deepcopy(profile.face)
        rt.cfg.source = copy.deepcopy(profile.source)
        rt.cfg.recognizer = copy.deepcopy(profile.recognizer)
        if profile.algorithms is not None:
            for name in ALGORITHM_SPECS:
                setattr(rt.cfg.algorithm, name, name in profile.algorithms)
        if revision is not None:
            rt.revision = int(revision)
        self.cfg.faces[face_id] = profile
        if face_id == self.default_face:
            self.cfg.face = copy.deepcopy(profile.face)
            self.cfg.source = copy.deepcopy(profile.source)
            self.cfg.recognizer = copy.deepcopy(profile.recognizer)

    def remove(self, face_id: str) -> None:
        self._faces.pop(face_id, None)
        self.cfg.faces.pop(face_id, None)
        if self.default_face == face_id:
            self.default_face = next(iter(self._faces), "")
            self.cfg.app.default_face = self.default_face

    def close(self):
        for rt in self._faces.values():
            if rt.source is not None and hasattr(rt.source, "close"):
                try:
                    rt.source.close()
                except Exception:
                    pass
