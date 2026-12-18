"""长驻子进程管理：trainer daemon。"""
from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from yyzj.config_store import ConfigStore, now_text
from yyzj.trainer.runner import kill_tree

log = logging.getLogger("yyzj.processes")


CHILD_LOG_MAX_BYTES = 8 * 1024 * 1024
CHILD_LOG_BACKUPS = 3


def rotate_log(path: Path, max_bytes: int = CHILD_LOG_MAX_BYTES, backups: int = CHILD_LOG_BACKUPS) -> bool:
    """每次拉起子进程前，若日志超过 max_bytes 就轮转（path → path.1 → …，最旧的删除）。

    子进程把标准输出/错误直接写到这个文件，运行期间无法轮转；有 trainer 自动拉起后，
    至少每次重启都会截断，不会无限增长。
    """
    try:
        if not path.is_file() or path.stat().st_size <= max_bytes:
            return False
        for i in range(backups, 0, -1):
            src = path if i == 1 else path.with_name(f"{path.name}.{i - 1}")
            dst = path.with_name(f"{path.name}.{i}")
            if src.exists():
                dst.unlink(missing_ok=True)
                src.replace(dst)
        return True
    except OSError as exc:
        log.warning("轮转日志失败 %s：%s", path, exc)
        return False


class _DataChangeLock:
    """跨进程独占锁：校正写库与训练器启动互斥。

    threading.RLock 只挡本进程线程；多 worker 或另一个进程拉起 trainer 时失效。
    文件锁随进程退出由 OS 释放，不会留下死锁标记。支持同一线程重入。
    """

    def __init__(self, path: Path):
        self.path = Path(path).with_suffix(".data-change.lock")
        self._thread = threading.RLock()
        self._fh = None
        self._depth = 0

    def __enter__(self):
        self._thread.acquire()
        try:
            if self._depth == 0:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._fh = open(self.path, "a+b")
                if self._fh.seek(0, os.SEEK_END) == 0:
                    self._fh.write(b"\0")
                    self._fh.flush()
                self._fh.seek(0)
                if os.name == "nt":
                    import msvcrt
                    # LK_LOCK 只重试约 10 次；大库备份可能更久，改由自己等待。
                    fd = self._fh.fileno()
                    while True:
                        try:
                            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            time.sleep(0.1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX)
            self._depth += 1
        except Exception:
            if self._fh is not None:
                self._fh.close()
                self._fh = None
            self._thread.release()
            raise
        return self

    def __exit__(self, *exc):
        try:
            self._depth -= 1
            if self._depth == 0:
                if os.name == "nt":
                    import msvcrt
                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
                self._fh.close()
                self._fh = None
        finally:
            self._thread.release()


class ProcessSupervisor:
    def __init__(self, store: ConfigStore, base_dir: Path, log_dir: Path, boot_id: str):
        self.store = store
        self.base_dir = Path(base_dir)
        self.log_dir = Path(log_dir)
        self.boot_id = boot_id
        self._children: dict[tuple[str, str], subprocess.Popen] = {}
        self._logs: dict[tuple[str, str], object] = {}
        self.allow_start = True
        self.data_change_lock = _DataChangeLock(store.path)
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
        env["YYZJ_NO_CONSOLE_LOG"] = "1"      # trainer 有自己的轮转日志，别再重复写进 child.log
        return env

    def _spawn(self, kind: str, face_id: str, argv: list[str], log_name: str) -> dict:
        key = (kind, face_id)
        self._stop(key)
        path = self.log_dir / log_name
        rotate_log(path)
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
        if child is not None:
            # 本进程拉起的 trainer 以子进程实际状态为准；配置库里的 running 行在它崩溃后不会自己变
            return child.poll() is None
        row = self.store.get_process("trainer", "")
        return bool(row and row.get("status") == "running" and row.get("pid"))

    def ensure_trainer(self) -> dict:
        with self.data_change_lock:
            return self._ensure_trainer()

    def _ensure_trainer(self) -> dict:
        if not self.allow_start:
            return {}
        if self.trainer_running():
            row = self.store.get_process("trainer", "")
            return row or {}
        self.status()          # 先把已退出的旧子进程记为 failed、中断它的任务
        return self._spawn(
            "trainer", "",
            [sys.executable, "-c",
             "import sys; sys.argv[0]='yyzj-trainer'; "
             "from yyzj.trainer.__main__ import main; sys.exit(main())",
             "daemon", "--config-db", str(self.store.path)],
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
