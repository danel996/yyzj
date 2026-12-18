"""并行训练调度：进程隔离、并发上限、worker 结果收集。

trainer daemon 负责把面级任务分发给线程；每个任务再用这个模块启动
``python -m yyzj.trainer worker`` 子进程。算法之间不共享解释器，TensorFlow /
各算法重型框架的全局状态互不影响，取消和崩溃也更可控。
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from yyzj.config import Config
from yyzj.core.algorithms import title

POLL_SECONDS = 0.5
KILL_GRACE_SECONDS = 10.0
# 自适应并发时单个训练进程的保守内存预算；不作为用户配置项。
WORKER_MEMORY_MB = 1200


class SlotLimiter:
    """跨任务共享的算法并发槽位，按申请顺序排队。"""

    def __init__(self, limit: int):
        self.limit = max(1, int(limit))
        self._active = 0
        self._queue: deque[object] = deque()
        self._lock = threading.Condition()

    def acquire(self, cancel=None) -> bool:
        ticket = object()
        with self._lock:
            self._queue.append(ticket)
            try:
                while self._queue and self._queue[0] is not ticket:
                    if cancel is not None and cancel():
                        self._queue.remove(ticket)
                        self._lock.notify_all()
                        return False
                    self._lock.wait(POLL_SECONDS)
                while self._active >= self.limit:
                    if cancel is not None and cancel():
                        self._queue.remove(ticket)
                        self._lock.notify_all()
                        return False
                    self._lock.wait(POLL_SECONDS)
                self._queue.popleft()
                self._active += 1
                return True
            except BaseException:
                if ticket in self._queue:
                    self._queue.remove(ticket)
                    self._lock.notify_all()
                raise

    def release(self) -> None:
        with self._lock:
            if self._active > 0:
                self._active -= 1
            self._lock.notify_all()

    @property
    def active(self) -> int:
        with self._lock:
            return self._active


def _windows_memory_mb() -> int | None:
    if os.name != "nt":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    try:
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(stat)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            return int(stat.ullAvailPhys // (1024 * 1024))
    except Exception:
        pass
    return None


def available_memory_mb() -> int | None:
    """可用物理内存（MB）；读不到时返回 None。"""
    if os.name == "nt":
        return _windows_memory_mb()
    try:
        info = Path("/proc/meminfo").read_text(encoding="utf-8")
        for line in info.splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return None


def _as_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def parallel_plan(cfg: Config, log=None) -> tuple[int, int]:
    """返回 (实际算法并发数, 每个 worker 的计算线程数)。

    ``max_parallel_algorithms`` 是上限；``parallel_adaptive`` 打开时再按 CPU
    和可用内存下调，避免 8 个训练进程把大屏推理拖垮。
    """
    tc = cfg.train
    upper = max(1, _as_int(tc.max_parallel_algorithms, 8))
    cpu = os.cpu_count() or 4
    threads = max(1, cpu // upper)
    cpu_cap = max(1, cpu // max(1, threads))

    if not bool(tc.parallel_adaptive):
        if log is not None:
            log(f"训练并发：配置上限 {upper}，每个 worker {threads} 线程（未启用自适应）")
        return upper, threads

    mem_cap = cpu_cap
    avail = available_memory_mb()
    if avail is not None:
        reserve = max(1536, int(avail * 0.2))
        usable = max(0, avail - reserve)
        mem_cap = max(1, usable // WORKER_MEMORY_MB)

    # 先按上限估一个并发，再让每个 worker 吃掉剩余 CPU；迭代几次直到稳定。
    effective = max(1, min(upper, cpu_cap, mem_cap))
    for _ in range(4):
        threads = max(1, cpu // max(1, effective))
        cpu_cap = max(1, cpu // max(1, threads))
        new_effective = max(1, min(upper, cpu_cap, mem_cap))
        if new_effective == effective:
            break
        effective = new_effective
    if log is not None:
        mem_text = f"可用 {avail} MB" if avail is not None else "可用内存未知"
        log(f"训练并发：上限 {upper}，CPU {cpu} 核/{threads} 线程 → {cpu_cap}，"
            f"{mem_text}/每 worker {WORKER_MEMORY_MB} MB → {mem_cap}，"
            f"实际 {effective}")
    return effective, threads


def _worker_env(threads: int, store_path: Path) -> dict:
    env = os.environ.copy()
    env["YYZJ_CONFIG_DB"] = str(store_path)
    env["YYZJ_TRAIN_THREADS"] = str(max(1, int(threads)))
    env["PYTHONUNBUFFERED"] = "1"
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                "NUMEXPR_NUM_THREADS", "LOKY_MAX_CPU_COUNT"):
        env[key] = str(max(1, int(threads)))
    env["TF_NUM_INTRAOP_THREADS"] = str(max(1, int(threads)))
    env["TF_NUM_INTEROP_THREADS"] = str(max(1, int(threads) // 2))
    return env


def _creationflags() -> int:
    if os.name != "nt":
        return 0
    # 训练线程始终低于正常优先级，避免并行训练抢占大屏推理。
    return (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0))


def kill_tree(proc: subprocess.Popen) -> None:
    """结束 worker 及其子进程；Windows 用 taskkill /T。"""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=15,
            )
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), 15)
        except Exception:
            proc.terminate()
    try:
        proc.wait(timeout=KILL_GRACE_SECONDS)
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=5)
        except Exception:
            pass


def _tail(path: Path, lines: int = 20) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


def _read_result(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _cancelled(store, job_id: int, stop_event) -> bool:
    if stop_event is not None and stop_event.is_set():
        return True
    job = store.get_job(job_id)
    return bool(job and job.get("cancel_requested"))


def _run_one(store, cfg: Config, job: dict, task: dict, limiter: SlotLimiter, *,
             force: bool, threads: int, result_dir: Path, job_log: Path,
             stop_event, log) -> dict:
    algorithm = str(task["algorithm"])
    mode = str(task.get("mode") or "finetune")
    job_id = int(job["id"])
    result_path = result_dir / f"{int(job_id)}-{algorithm}.json"
    worker_log = job_log.parent / f"{int(job_id)}-{algorithm}.log"

    def cancel() -> bool:
        return _cancelled(store, job_id, stop_event)

    if not limiter.acquire(cancel):
        return {"algorithm": algorithm, "mode": mode, "ok": False,
                "cancelled": True, "message": "任务已取消"}

    proc = None
    try:
        if cancel():
            return {"algorithm": algorithm, "mode": mode, "ok": False,
                    "cancelled": True, "message": "任务已取消"}
        try:
            result_path.unlink()
        except OSError:
            pass
        argv = [
            sys.executable, "-c",
            "import sys; sys.argv[0]='yyzj-trainer'; "
            "from yyzj.trainer.__main__ import main; sys.exit(main())",
            "worker",
            "--config-db", str(store.path),
            "--job", str(job_id),
            "--face", str(cfg.face.id),
            "--algorithm", algorithm,
            "--mode", mode,
            "--result", str(result_path),
            "--parent-pid", str(os.getpid()),
        ]
        if force:
            argv.append("--force")
        worker_log.parent.mkdir(parents=True, exist_ok=True)
        log(f"face={cfg.face.id} alg={algorithm} 启动训练进程 mode={mode}")
        with open(worker_log, "ab", buffering=0) as handle:
            proc = subprocess.Popen(
                argv, cwd=str(cfg.base_dir), env=_worker_env(threads, store.path),
                stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                creationflags=_creationflags(), start_new_session=(os.name != "nt"),
            )
        while proc.poll() is None:
            if cancel():
                log(f"face={cfg.face.id} alg={algorithm} 收到取消，终止训练进程")
                kill_tree(proc)
                break
            time.sleep(POLL_SECONDS)

        result = _read_result(result_path)
        if result is not None:
            result.setdefault("algorithm", algorithm)
            result.setdefault("mode", mode)
            result.setdefault("ok", bool(result.get("ok", True)))
            if cancel():
                result["cancelled"] = True
            log(f"face={cfg.face.id} alg={algorithm} 结束："
                f"{result.get('version') or result.get('status') or result.get('message')}")
            return result
        if cancel():
            return {"algorithm": algorithm, "mode": mode, "ok": False,
                    "cancelled": True, "message": "任务已取消"}
        code = proc.returncode if proc is not None else None
        detail = _tail(worker_log)
        message = f"训练进程退出码 {code}，未生成结果"
        if detail:
            message += f"：{detail}"
        log(f"face={cfg.face.id} alg={algorithm} 失败：{message}")
        return {"algorithm": algorithm, "mode": mode, "ok": False,
                "message": message, "error": message}
    except Exception as exc:
        if proc is not None:
            kill_tree(proc)
        log(f"face={cfg.face.id} alg={algorithm} 异常：{exc}")
        return {"algorithm": algorithm, "mode": mode, "ok": False,
                "message": str(exc), "error": str(exc)}
    finally:
        limiter.release()


def run_batch(store, cfg: Config, job: dict, tasks: list[dict], limiter: SlotLimiter, *,
              force: bool = False, threads: int = 1, parallel: bool = True,
              stop_event=None, log=print) -> list[dict]:
    """执行一个任务里的算法批次，返回按输入顺序排列的结果。

    ``parallel=False`` 时同一任务内的算法逐个执行（仍使用独立 worker 进程），
    用于用户选择串行训练；其他工作面任务是否并行由 daemon 的调度决定。
    """
    if not tasks:
        return []
    job_id = int(job["id"])
    job_log = Path(job.get("log_path") or (cfg.var_dir / "logs" / "jobs" / f"{job_id}.log"))
    result_dir = job_log.parent / f"{job_id}"
    result_dir.mkdir(parents=True, exist_ok=True)
    total = len(tasks)
    done = 0
    results: list[dict] = []

    def _report(result: dict) -> None:
        nonlocal done
        done += 1
        results.append(result)
        label = "已取消" if result.get("cancelled") else ("✓" if result.get("ok") else "✗")
        finished = "、".join(
            f"{title(r.get('algorithm') or '')}{'✓' if r.get('ok') else ('…' if r.get('cancelled') else '✗')}"
            for r in results
        )
        try:
            store.update_job(
                job_id, progress=min(1.0, done / total),
                message=f"{'并行' if parallel else '串行'}训练 {done}/{total} 完成：{finished}",
            )
        except Exception:
            pass
        log(f"face={cfg.face.id} {'并行' if parallel else '串行'}训练 "
            f"{done}/{total}：{result.get('algorithm')} {label}")

    if not parallel:
        for task in tasks:
            try:
                result = _run_one(store, cfg, job, task, limiter,
                                  force=force, threads=threads, result_dir=result_dir,
                                  job_log=job_log, stop_event=stop_event, log=log)
            except Exception as exc:
                result = {"algorithm": task.get("algorithm"), "mode": task.get("mode"),
                          "ok": False, "message": str(exc), "error": str(exc)}
            _report(result)
            if result.get("cancelled"):
                break
    else:
        with ThreadPoolExecutor(max_workers=max(1, total)) as pool:
            futures = {
                pool.submit(_run_one, store, cfg, job, task, limiter,
                            force=force, threads=threads, result_dir=result_dir,
                            job_log=job_log, stop_event=stop_event, log=log): task
                for task in tasks
            }
            for future in as_completed(futures):
                task = futures[future]
                try:
                    result = future.result()
                except Exception as exc:
                    result = {"algorithm": task.get("algorithm"), "mode": task.get("mode"),
                              "ok": False, "message": str(exc), "error": str(exc)}
                result.setdefault("algorithm", task.get("algorithm"))
                result.setdefault("mode", task.get("mode"))
                _report(result)

    order = {str(t["algorithm"]): i for i, t in enumerate(tasks)}
    results.sort(key=lambda r: order.get(str(r.get("algorithm")), len(order)))
    return results


def schedule_log_message(results: list[dict]) -> str:
    """把一组 worker 结果压成一行任务摘要。"""
    parts = []
    for r in results:
        alg = title(str(r.get("algorithm") or ""))
        if r.get("cancelled"):
            parts.append(f"{alg} 已取消")
        elif not r.get("ok"):
            parts.append(f"{alg} 失败：{r.get('error') or r.get('message') or '未知错误'}")
        elif r.get("waiting"):
            parts.append(f"{alg} 等待数据")
        else:
            version = r.get("version") or "已跳过"
            status = r.get("status")
            parts.append(f"{alg} {version}" + (f"（{status}）" if status else ""))
    return "；".join(parts) or "没有算法任务"
