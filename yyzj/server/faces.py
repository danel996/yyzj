"""多工作面运行时：每个工作面独立的 Config/Db/Service/数据源。"""
from __future__ import annotations

from dataclasses import dataclass

from yyzj.config import Config
from yyzj.core.algorithms import enabled_algorithms
from yyzj.server.service import Service
from yyzj.storage.db import Db


@dataclass
class FaceRuntime:
    face_id: str
    cfg: Config
    db: Db
    svc: Service
    source: object | None = None


class FaceRegistry:
    """按 profile 创建并缓存所有工作面的运行时。

    首版在启动时一次性创建全部工作面；工作面数量预期为 2–5 个。
    """

    def __init__(self, cfg: Config, source_override=None, no_ingest: bool = False):
        self.cfg = cfg
        self.no_ingest = no_ingest
        self.default_face = cfg.app.default_face or (cfg.face_ids[0] if cfg.face_ids else cfg.face.id)
        self._faces: dict[str, FaceRuntime] = {}
        for face_id in cfg.face_ids:
            face_cfg = cfg.for_face(face_id)
            db = Db(face_cfg.db_path)
            # 生产路径由 server/app.py 的 opcua_face_loop 采集；source_override
            # 只用于测试注入。
            source = None
            if not no_ingest and source_override is not None and face_id == self.default_face:
                source = source_override
            self._faces[face_id] = FaceRuntime(face_id=face_id, cfg=face_cfg, db=db,
                                               svc=Service(face_cfg, db, source), source=source)

    @property
    def face_ids(self) -> list[str]:
        return list(self._faces)

    def resolve(self, face_id: str | None) -> str:
        """空值取默认面；未知面抛 KeyError。"""
        fid = face_id or self.default_face
        if fid not in self._faces:
            raise KeyError(fid)
        return fid

    def get(self, face_id: str | None = None) -> FaceRuntime:
        return self._faces[self.resolve(face_id)]

    @property
    def default(self) -> FaceRuntime:
        return self._faces[self.default_face]

    def all(self) -> list[FaceRuntime]:
        return list(self._faces.values())

    def info(self) -> list[dict]:
        return [{"id": rt.face_id,
                 "name": rt.cfg.face.name or rt.face_id,
                 "n_supports": int(rt.cfg.face.n_supports),
                 "algorithms": enabled_algorithms(rt.cfg),
                 "default": rt.face_id == self.default_face}
                for rt in self._faces.values()]

    def close(self):
        for rt in self._faces.values():
            if rt.source is not None and hasattr(rt.source, "close"):
                try:
                    rt.source.close()
                except Exception:
                    pass
