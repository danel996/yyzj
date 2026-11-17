"""长驻子进程管理：trainer daemon。"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from yyzj.config_store import ConfigStore, now_text
from yyzj.trainer.runner import kill_tree

log = logging.getLogger("yyzj.processes")


class ProcessSupervisor:
    def __init__(self, store: ConfigStore, base_dir: Path, log_dir: Path, boot_id: str):
        self.store = store
        self.base_dir = Path(base_dir)
        self.log_dir = Path(log_dir)
        self.boot_id = boot_id
        self._children: dict[tuple[str, str], subprocess.Popen] = {}
        self._logs: dict[tuple[str, str], object] = {}
        self.allow_start = True
        self._job = None
        if os.name == "nt":
            try:
                # KILL_ON_JOB_CLOSE：serve 崩溃/被关窗时，trainer 子进程一起结束。
                from scripts.launch import _create_job
                self._job = _create_job()
            except Exception:
                self._job = None
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def _env(self) -> dict:
        env = os.environ.copy()
        env["YYZJ_CONFIG_DB"] = str(self.store.path)
        env["YYZJ_BOOT_ID"] = self.boot_id
        return env

    def _spawn(self, kind: str, face_id: str, argv: list[str], log_name: str) -> dict:
        key = (kind, face_id)
        self._stop(key)
        path = self.log_dir / log_name
        handle = open(path, "ab", buffering=0)
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            child = subprocess.Popen(
                argv, cwd=str(self.base_dir), env=self._env(),
                stdout=handle, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, creationflags=flags,
            )
        except Exception:
            handle.close()
            raise
        if self._job is not None:
            try:
                from scripts.launch import _assign
                _assign(self._job, child.pid)
            except Exception:
                pass
        self._children[key] = child
        self._logs[key] = handle
        self.store.upsert_process(kind, face_id, pid=child.pid, status="running",
                                  message="", log_path=str(path))
        return self.store.get_process(kind, face_id) or {}

    def _interrupt_trainer_jobs(self, reason: str) -> None:
        for status in ("running", "cancelling"):
            for job in self.store.list_jobs(status=status, limit=100):
                self.store.update_job(
                    job["id"], status="interrupted", finished_at=now_text(),
                    message=reason,
                )

    def _stop(self, key: tuple[str, str], timeout: float = 10.0) -> None:
        if key[0] == "trainer":
            self._interrupt_trainer_jobs("训练器停止，任务已中断")
        child = self._children.pop(key, None)
        handle = self._logs.pop(key, None)
        if child is not None and child.poll() is None:
            try:
                if os.name == "nt":
                    # 给 trainer 一个处理 SIGBREAK 的机会，让并行 worker 自己退出；
                    # 不响应时再整棵进程树强杀。
                    child.send_signal(signal.CTRL_BREAK_EVENT)
                    child.wait(timeout=timeout)
                else:
                    child.terminate()
                    child.wait(timeout=timeout)
            except Exception:
                kill_tree(child)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        kind, face_id = key
        row = self.store.get_process(kind, face_id)
        if row is not None:
            self.store.upsert_process(kind, face_id, pid=None, status="stopped",
                                      message=row.get("message") or "",
                                      log_path=row.get("log_path"),
                                      started_at=row.get("started_at"))

    def trainer_running(self) -> bool:
        child = self._children.get(("trainer", ""))
        if child is not None and child.poll() is None:
            return True
        row = self.store.get_process("trainer", "")
        return bool(row and row.get("status") == "running" and row.get("pid"))

    def ensure_trainer(self) -> dict:
        if not self.allow_start:
            return {}
        if self.trainer_running():
            row = self.store.get_process("trainer", "")
            return row or {}
        return self._spawn(
            "trainer", "",
            [sys.executable, "-m", "yyzj.trainer", "daemon", "--config-db", str(self.store.path)],
            "trainer-child.log",
        )

    def stop_trainer(self) -> None:
        self._stop(("trainer", ""))

    def status(self) -> list[dict]:
        rows = {r["kind"] + ":" + r["face_id"]: r for r in self.store.list_processes()}
        for key, child in list(self._children.items()):
            if child.poll() is not None:
                kind, face_id = key
                if kind == "trainer":
                    self._interrupt_trainer_jobs(
                        f"训练器退出（退出码 {child.returncode}），任务已中断")
                row = rows.get(kind + ":" + face_id)
                self.store.upsert_process(kind, face_id, pid=None, status="failed",
                                          message=f"进程退出码 {child.returncode}",
                                          log_path=(row or {}).get("log_path"),
                                          started_at=(row or {}).get("started_at"))
                self._children.pop(key, None)
                handle = self._logs.pop(key, None)
                if handle is not None:
                    try:
                        handle.close()
                    except Exception:
                        pass
        return self.store.list_processes()

    def stop_all(self) -> None:
        for key in list(self._children):
            self._stop(key)
        for row in self.store.list_processes():
            if row.get("status") == "running":
                self.store.upsert_process(row["kind"], row["face_id"], pid=None,
                                          status="stopped", message="serve 退出",
                                          log_path=row.get("log_path"),
                                          started_at=row.get("started_at"))
