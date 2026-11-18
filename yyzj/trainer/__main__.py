"""训练器：消费配置库中的 jobs，执行 bootstrap / 手动/自动训练。

开发/应急仍可用 CLI：
    python -m yyzj.trainer bootstrap --face <id> --algorithm RF_LSTM
    python -m yyzj.trainer once --face <id> --mode full
    python -m yyzj.trainer daemon
现场主流程由 serve 在 UI 中启停，不再需要 trainer.bat。

并发模型：daemon 用有界线程池同时执行多个面级任务；每个任务内部再为每个算法
启动一个 ``yyzj.trainer worker`` 子进程，由全局 SlotLimiter 限制算法并发数。
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from yyzj.config import load_config
from yyzj.config_store import ConfigStore, JobConflict, now_text
from yyzj.core.algorithms import DEFAULT_MAIN, enabled_algorithms, title
from yyzj.core.cancel import Cancelled
from yyzj.job_logs import prune_job_artifacts
from yyzj.logs import setup_logging
from yyzj.storage.db import Db
from yyzj.trainer import core, runner

HEARTBEAT_SECONDS = 60
PRUNE_SECONDS = 6 * 3600       # 旧训练任务日志清理周期
_HISTORY_LOCK = threading.Lock()


def log(msg):
    logging.getLogger("yyzj.trainer").info(msg)


def _job_log(store, job: dict, msg: str) -> None:
    log(msg)
    path = job.get("log_path")
    if not path:
        return
    try:
        from pathlib import Path
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{now_text()} {msg}\n")
    except Exception:
        pass


def _cancelled(store, job_id: int, stop_event=None) -> bool:
    if stop_event is not None and stop_event.is_set():
        return True
    job = store.get_job(job_id)
    return bool(job and job.get("cancel_requested"))


def _emit(db, stage: str, message: str, **extra) -> None:
    try:
        db.add_event("train_progress", {"stage": stage, "message": message, **extra})
    except Exception:
        pass


def _tasks_for_job(job: dict, fc) -> list[dict]:
    """解析任务里的算法批次；兼容旧 job（只有 algorithm/mode 字段）。"""
    params = job.get("params") or {}
    if job["kind"] == "bootstrap":
        algorithms = list(params.get("algorithms") or enabled_algorithms(fc))
        return [{"algorithm": alg, "mode": "bootstrap"} for alg in algorithms]

    raw = params.get("algorithms")
    if isinstance(raw, list) and raw:
        if isinstance(raw[0], dict):
            return [{"algorithm": str(t["algorithm"]),
                     "mode": str(t.get("mode") or job.get("mode") or "finetune")}
                    for t in raw if t.get("algorithm")]
        return [{"algorithm": str(a), "mode": str(job.get("mode") or "finetune")}
                for a in raw]
    alg = job.get("algorithm") or DEFAULT_MAIN
    return [{"algorithm": alg, "mode": job.get("mode") or "finetune"}]


def _parallel_for_job(job: dict, fc) -> bool:
    value = (job.get("params") or {}).get("parallel")
    if isinstance(value, bool):
        return value
    return bool(fc.train.parallel_training)


def _failure_text(results: list[dict]) -> str:
    return "；".join(
        f"{title(str(r.get('algorithm') or ''))}: {r.get('error') or r.get('message') or '训练失败'}"
        for r in results if not r.get("ok") and not r.get("cancelled")
    )


def _mark_cancelled(store: ConfigStore, job_id: int, message: str) -> None:
    """标记取消；trainer 停止时已经写成 interrupted 的任务不要覆盖。"""
    current = store.get_job(job_id)
    if current is not None and current.get("status") == "interrupted":
        return
    store.update_job(job_id, status="cancelled", progress=1.0,
                     finished_at=now_text(), message=message)


def _run_recognizer_job(store: ConfigStore, fc, job: dict, db, cancel) -> None:
    """训练按面切刀识别模型；成功只生成候选版本，不自动启用。"""
    from yyzj.ingest.recognizer import plugins

    face_id = job["face_id"]
    # 训练实现属于面所选的识别器；不可训练的识别器直接失败并说明原因
    try:
        recognizer_train = plugins.trainer(plugins.of_cfg(fc))
    except Exception as exc:
        store.update_job(int(job["id"]), status="failed", progress=1.0,
                         finished_at=now_text(), message=str(exc))
        _job_log(store, job, f"任务失败：{exc}")
        return
    job_id = int(job["id"])

    def logmsg(message: str) -> None:
        _job_log(store, job, message)

    def progress(value: float) -> None:
        try:
            store.update_job(job_id, progress=float(value))
        except Exception:
            pass

    try:
        store.update_job(job_id, progress=0.01, message="正在准备识别模型训练数据")
        result = recognizer_train.train_recognizer(
            fc, db, force=bool(job.get("force")), log=logmsg,
            cancel=cancel, progress=progress)
        version = result["version"]
        message = f"识别模型 {version} 已生成（候选，需在页面手动启用）"
        store.update_job(job_id, status="succeeded", progress=1.0,
                         finished_at=now_text(), message=message)
        db.add_event("recognizer_trained", {"version": version,
                                            "metrics": result.get("metrics") or {}})
        logmsg(message)
    except recognizer_train.WaitingForData as exc:
        store.update_job(job_id, status="succeeded", progress=1.0,
                         finished_at=now_text(), message=str(exc))
        logmsg(f"等待数据：{exc}")
    except Cancelled as exc:
        _mark_cancelled(store, job_id, str(exc) or "已取消")
        logmsg(f"任务取消：{exc}")
    except Exception as exc:
        traceback.print_exc()
        store.update_job(job_id, status="failed", progress=1.0,
                         finished_at=now_text(), message=str(exc) or exc.__class__.__name__)
        logmsg(f"任务失败：{exc}")


def run_job(store: ConfigStore, cfg, job: dict, boot_id: str,
            limiter: runner.SlotLimiter | None = None, stop_event=None) -> None:
    job_id = int(job["id"])
    face_id = job["face_id"]
    store.update_job(
        job_id, status="running",
        started_at=job.get("started_at") or now_text(), boot_id=boot_id,
        message="开始执行",
    )
    try:
        if face_id not in cfg.face_ids:
            raise RuntimeError(f"工作面 {face_id} 不在当前配置中，可能已被删除")
        fc = cfg.for_face(face_id)
        db = Db(fc.db_path)
        cancel = lambda: _cancelled(store, job_id, stop_event)
        if job["kind"] == "recognizer":
            _run_recognizer_job(store, fc, job, db, cancel)
            return
        if limiter is None:
            effective, _ = runner.parallel_plan(fc, log=log)
            limiter = runner.SlotLimiter(effective)
        threads = runner.parallel_plan(fc)[1]
        tasks = _tasks_for_job(job, fc)
        if not tasks:
            raise RuntimeError("没有启用算法，无法初始化")
        seen = set()
        unique_tasks = []
        for task in tasks:
            if task["algorithm"] in seen:
                continue
            seen.add(task["algorithm"])
            unique_tasks.append(task)
        tasks = unique_tasks

        if job["kind"] == "bootstrap":
            algorithms = [t["algorithm"] for t in tasks]
            params = job.get("params") or {}
            parallel = _parallel_for_job(job, fc)
            mode_text = "并行" if parallel else "串行"
            store.set_onboarding(face_id, "training", f"{len(algorithms)} 个算法{mode_text}训练中")
            store.update_job(job_id, progress=0.01,
                             message=f"准备{mode_text}训练 {len(algorithms)} 个算法")
            _emit(db, "started", f"开始{mode_text}初始化 {len(algorithms)} 个算法",
                  algorithms=algorithms, parallel=parallel)
            _job_log(store, job, f"face={face_id} bootstrap {mode_text}算法："
                                 f"{', '.join(algorithms)}")
            # 历史只导入一次；worker 只训练，不会重复写 cuts。
            with _HISTORY_LOCK:
                core.prepare_history(
                    fc, db, log=log,
                    reimport=bool(params.get("reimport")),
                    path=params.get("file") or None,
                    cancel=cancel,
                )
            if cancel():
                raise Cancelled("任务已请求取消")
            results = runner.run_batch(
                store, fc, job, tasks, limiter,
                force=bool(job["force"]), threads=threads,
                parallel=parallel, stop_event=stop_event, log=log,
            )
            if any(r.get("cancelled") for r in results) or cancel():
                _mark_cancelled(store, job_id, "已取消")
                _emit(db, "cancelled", "初始化已取消")
                store.set_onboarding(face_id, "failed", "训练已取消")
                return
            failures = _failure_text(results)
            if failures:
                message = f"训练失败：{failures}"
                store.update_job(job_id, status="failed", progress=1.0,
                                 finished_at=now_text(), message=message)
                store.set_onboarding(face_id, "failed", message)
                _emit(db, "failed", message)
                _job_log(store, job, message)
                return
            message = f"训练完成：{runner.schedule_log_message(results)}"
            store.update_job(job_id, status="succeeded", progress=1.0,
                             finished_at=now_text(), message=message)
            store.set_onboarding(face_id, "ready", "")
            _emit(db, "finished", message, algorithms=algorithms)
            _job_log(store, job, message)
            return

        if job["kind"] == "train":
            for t in tasks:
                if t["algorithm"] not in enabled_algorithms(fc):
                    raise RuntimeError(f"算法未启用：{t['algorithm']}")
            parallel = _parallel_for_job(job, fc)
            mode_text = "并行" if parallel else "串行"
            store.update_job(job_id, progress=0.01,
                             message=f"正在{mode_text}训练 {len(tasks)} 个算法")
            _emit(db, "started", f"开始{mode_text}训练 {len(tasks)} 个算法",
                  algorithms=[t["algorithm"] for t in tasks], parallel=parallel)
            _job_log(store, job, f"face={face_id} train {mode_text}算法："
                                 f"{', '.join(t['algorithm'] for t in tasks)}")
            results = runner.run_batch(
                store, fc, job, tasks, limiter, force=False, threads=threads,
                parallel=parallel, stop_event=stop_event, log=log,
            )
            if any(r.get("cancelled") for r in results) or cancel():
                _mark_cancelled(store, job_id, "已取消")
                _job_log(store, job, "任务取消")
                return
            failures = _failure_text(results)
            message = runner.schedule_log_message(results)
            if failures:
                status = "failed"
                message = f"训练失败：{failures}"
            else:
                status = "succeeded"
            store.update_job(job_id, status=status, progress=1.0,
                             finished_at=now_text(), message=message)
            _emit(db, "finished" if status == "succeeded" else "failed", message,
                  algorithms=[t["algorithm"] for t in tasks])
            _job_log(store, job, message)
            return

        raise RuntimeError(f"未知任务类型：{job['kind']}")
    except core.WaitingForData as exc:
        store.update_job(job_id, status="succeeded", progress=1.0,
                         finished_at=now_text(), message=str(exc))
        _job_log(store, job, f"等待数据：{exc}")
    except Cancelled as exc:
        _mark_cancelled(store, job_id, str(exc) or "已取消")
        _job_log(store, job, f"任务取消：{exc}")
        if job["kind"] == "bootstrap":
            store.set_onboarding(face_id, "failed", "训练已取消")
    except Exception as exc:
        traceback.print_exc()
        store.update_job(job_id, status="failed", progress=1.0, finished_at=now_text(),
                         message=str(exc) or exc.__class__.__name__)
        _job_log(store, job, f"任务失败：{exc}")
        if job["kind"] == "bootstrap":
            store.set_onboarding(face_id, "failed", str(exc) or "训练失败")


def _auto_failure_backoff(store: ConfigStore, fc, face_id: str) -> bool:
    """最近的自动训练任务连续失败时，按退避时长暂停该面的自动入队；返回 True 表示还在退避中。

    失败的任务不产生模型版本，due_mode 每个轮询周期都会再判一次“该训练了”，
    不退避就会无限重试同一个失败（例如内存不足）。手动训练不受影响。
    """
    failures = 0
    last_finished = None
    for job in store.list_jobs(face_id=face_id, kind="train", limit=20):
        if not (job.get("params") or {}).get("auto"):
            continue
        if job["status"] != "failed":
            break
        failures += 1
        last_finished = last_finished or job.get("finished_at")
    if not failures:
        return False
    try:
        age = (datetime.now() - datetime.fromisoformat(str(last_finished))).total_seconds()
    except (TypeError, ValueError):
        return False
    return age < core.retry_wait_seconds(fc, failures)


def _auto_enqueue(store: ConfigStore, cfg, log=log) -> None:
    """为没有活动任务的工作面创建一批自动训练任务（所有 due 算法同一 job）。"""
    for face_id in list(cfg.face_ids):
        if face_id not in cfg.faces:
            continue
        if store.active_job(face_id) is not None:
            continue
        try:
            fc = cfg.for_face(face_id)
            if _auto_failure_backoff(store, fc, face_id):
                continue
            db = Db(fc.db_path)
            settings = core.load_settings(fc, db)
            tasks = []
            for alg in enabled_algorithms(fc):
                mode = core.due_mode(fc, db, settings, algorithm=alg)
                if mode:
                    tasks.append({"algorithm": alg, "mode": mode})
            if not tasks:
                continue
            job = store.create_job(
                "train", face_id,
                algorithm=tasks[0]["algorithm"], mode=tasks[0]["mode"],
                params={"algorithms": tasks, "auto": True,
                        "parallel": bool(fc.train.parallel_training)},
            )
            log(f"自动训练入队 face={face_id} job={job['id']}："
                + ", ".join(f"{t['algorithm']}/{t['mode']}" for t in tasks))
        except JobConflict:
            continue
        except Exception:
            traceback.print_exc()


def _install_stop_handlers(stop_event: threading.Event) -> None:
    def _stop(signum, frame):
        log(f"收到停止信号 {signum}，等待运行中的训练结束")
        stop_event.set()

    for sig_name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _stop)
        except (OSError, ValueError):
            pass


def daemon(store: ConfigStore, cfg, boot_id: str) -> None:
    log(f"训练器启动 pid={os.getpid()} 配置库={store.path}")
    stop_event = threading.Event()
    _install_stop_handlers(stop_event)
    effective, threads = runner.parallel_plan(cfg, log=log)
    limiter = runner.SlotLimiter(effective)
    max_jobs_cap = max(1, runner._as_int(cfg.train.max_parallel_jobs, 4))
    executor = ThreadPoolExecutor(max_workers=max_jobs_cap, thread_name_prefix="trainer-job")
    futures: set = set()
    last_heartbeat = 0.0
    last_prune = 0.0
    try:
        while not stop_event.is_set():
            # 页面上的工作面增删/配置修改以配置库为准；每轮重新读取。
            cfg = load_config(store=store)
            if time.time() - last_prune >= PRUNE_SECONDS:
                last_prune = time.time()
                try:
                    prune_job_artifacts(store, cfg.var_dir / "logs" / "jobs",
                                        keep_days=float(cfg.train.job_keep_days))
                except Exception:
                    traceback.print_exc()
            store.upsert_process("trainer", "", pid=os.getpid(), status="running",
                                 message=f"消费任务队列 · 并发 {limiter.active}/{limiter.limit}",
                                 heartbeat_at=now_text())

            for future in list(futures):
                if future.done():
                    futures.discard(future)
                    try:
                        future.result()
                    except Exception:
                        traceback.print_exc()

            _auto_enqueue(store, cfg)
            max_jobs = max_jobs_cap if bool(cfg.train.parallel_training) else 1
            while len(futures) < max_jobs and not stop_event.is_set():
                job = store.claim_next_job(boot_id)
                if job is None:
                    break
                futures.add(executor.submit(
                    run_job, store, cfg, job, boot_id, limiter, stop_event))

            now_ts = time.time()
            if now_ts - last_heartbeat >= HEARTBEAT_SECONDS:
                log(f"心跳：queued={len(store.list_jobs(status='queued', limit=100))} "
                    f"running={len(store.list_jobs(status='running', limit=100))} "
                    f"并发={limiter.active}/{limiter.limit} 每个 worker {threads} 线程")
                last_heartbeat = now_ts
            stop_event.wait(cfg.train.poll_seconds)
    finally:
        stop_event.set()
        executor.shutdown(wait=True)
        log("训练器退出")


def _add_common(parser):
    parser.add_argument("--config-db", default=None, help="中心配置库路径")
    parser.add_argument("--face", default=None, help="只处理指定工作面 id")
    parser.add_argument("--all", action="store_true", help="处理所有工作面")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    # 单算法 worker 有自己的参数集合，直接转交，避免和 daemon 参数混在一起。
    if argv and argv[0] == "worker":
        from yyzj.trainer.worker import main as worker_main
        return worker_main(argv[1:])

    ap = argparse.ArgumentParser(description="训练器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--force", action="store_true")
    b.add_argument("--algorithm", default=DEFAULT_MAIN)
    b.add_argument("--reimport", action="store_true", help="按刀号覆盖已有历史记录（运维后门）")
    b.add_argument("--file", default=None, help="重导入使用的 xlsx 路径；不传则用面配置里的 history_xlsx")
    _add_common(b)
    d = sub.add_parser("daemon")
    _add_common(d)
    o = sub.add_parser("once")
    o.add_argument("--mode", choices=["finetune", "full"], default="finetune")
    o.add_argument("--algorithm", default=DEFAULT_MAIN)
    _add_common(o)
    r = sub.add_parser("recognizer", help="按面训练切刀识别模型（候选版本）")
    r.add_argument("--force", action="store_true", help="忽略确认刀数/天数门槛")
    _add_common(r)
    args = ap.parse_args(argv)

    store = ConfigStore(args.config_db)
    cfg = load_config(store=store)
    setup_logging(cfg.var_dir, "trainer")
    if args.face and args.face not in cfg.face_ids:
        print(f"未知工作面：{args.face}；可选：{', '.join(cfg.face_ids)}")
        return 1
    face_ids = ([args.face] if args.face else
                (cfg.face_ids if (args.all or args.cmd == "daemon") else [cfg.app.default_face]))
    if args.cmd == "bootstrap":
        for fid in face_ids:
            if not fid:
                continue
            fc = cfg.for_face(fid)
            db = Db(fc.db_path)
            core.bootstrap(fc, db, log=log, force=args.force, algorithm=args.algorithm,
                           reimport=getattr(args, "reimport", False),
                           path=getattr(args, "file", None))
    elif args.cmd == "daemon":
        daemon(store, cfg, os.environ.get("YYZJ_BOOT_ID", "dev"))
    elif args.cmd == "once":
        effective, _ = runner.parallel_plan(cfg, log=log)
        limiter = runner.SlotLimiter(effective)
        for fid in face_ids:
            if not fid:
                continue
            job = store.create_job("train", fid, algorithm=args.algorithm, mode=args.mode)
            run_job(store, cfg, job, os.environ.get("YYZJ_BOOT_ID", "dev"), limiter)
    elif args.cmd == "recognizer":
        from yyzj.ingest.recognizer import plugins
        for fid in face_ids:
            if not fid:
                continue
            fc = cfg.for_face(fid)
            db = Db(fc.db_path)
            try:
                recognizer_train = plugins.trainer(plugins.of_cfg(fc))
            except (plugins.NotTrainable, plugins.UnknownRecognizer) as exc:
                print(f"跳过 {fid}：{exc}")
                continue
            try:
                result = recognizer_train.train_recognizer(
                    fc, db, force=args.force, log=log)
            except recognizer_train.WaitingForData as exc:
                print(f"等待数据：{exc}")
                continue
            print(f"识别模型 {result['version']} 已生成（候选，需在页面手动启用）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
