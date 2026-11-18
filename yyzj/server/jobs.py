"""UI 任务：训练/初始化的提交、查询和日志。"""
from __future__ import annotations

import logging
from pathlib import Path

from yyzj.config_store import ConfigStore, JobConflict
from yyzj.server.profiles import ProfileError

log = logging.getLogger("yyzj.jobs")


class JobManager:
    def __init__(self, store: ConfigStore, supervisor, log_dir: Path, boot_id: str):
        self.store = store
        self.supervisor = supervisor
        self.log_dir = Path(log_dir)
        self.boot_id = boot_id

    def submit(self, kind: str, face_id: str, *, algorithm: str | None = None,
               mode: str | None = None, force: bool = False,
               params: dict | None = None) -> dict:
        if self.store.get_face(face_id) is None:
            raise ProfileError([{"field": "face", "message": "工作面不存在"}], status=404)
        if kind == "recognizer":
            from yyzj.ingest.recognizer import plugins
            rec = (self.store.get_face(face_id).get("recognizer") or {})
            try:
                plugins.trainer(rec.get("id") or plugins.DEFAULT_ID)
            except (plugins.NotTrainable, plugins.UnknownRecognizer) as exc:
                raise ProfileError([{"field": "recognizer.id", "message": str(exc)}],
                                   status=422) from exc
        self.log_dir.mkdir(parents=True, exist_ok=True)
        try:
            job = self.store.create_job(kind, face_id, algorithm=algorithm, mode=mode,
                                        force=force, params=params)
        except JobConflict as exc:
            raise ProfileError(
                [{"field": "job", "message": f"该工作面已有任务 #{exc.job_id}，请先等待或取消"}],
                status=409,
            ) from exc
        log_path = self.log_dir / f"{job['id']}.log"
        job = self.store.update_job(job["id"], log_path=str(log_path))
        try:
            self.supervisor.ensure_trainer()
        except Exception as exc:
            log.warning("训练器启动失败：%s", exc)
            self.store.update_job(job["id"], message=f"训练器启动失败：{exc}")
        return job

    def list(self, **filters) -> list[dict]:
        return self.store.list_jobs(**filters)

    def get(self, job_id: int) -> dict | None:
        return self.store.get_job(job_id)

    def cancel(self, job_id: int) -> dict:
        return self.store.cancel_job(job_id)

    def tail(self, job_id: int, lines: int = 200) -> str:
        job = self.store.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        path = Path(job.get("log_path") or "")
        if not path.is_file():
            return ""
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            content = f.readlines()
        return "".join(content[-max(1, int(lines)):])
