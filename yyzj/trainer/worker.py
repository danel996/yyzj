"""单个算法训练 worker。

由 trainer daemon / runner 以子进程方式启动，一个进程只训练一个算法，
训练完成后在本地做版本包校验和冒烟预测，结果写入 JSON 供父进程汇总。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from yyzj.config import load_config
from yyzj.config_store import ConfigStore, now_text
from yyzj.core.algorithms import DEFAULT_MAIN, title
from yyzj.core.cancel import Cancelled
from yyzj.logs import setup_logging
from yyzj.storage.db import Db
from yyzj.trainer import core

log = logging.getLogger("yyzj.trainer.worker")

WAIT_PARENT_SECONDS = 5.0


def _parent_alive(pid: int) -> bool:
    if not pid:
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        if not handle:
            return False
        try:
            return kernel32.WaitForSingleObject(handle, 0) != 0
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _watch_parent(pid: int) -> None:
    if not pid:
        return

    def _run():
        while True:
            time.sleep(WAIT_PARENT_SECONDS)
            if not _parent_alive(pid):
                # 父进程（trainer）已经退出，直接结束，避免留下孤儿训练进程。
                os._exit(3)

    threading.Thread(target=_run, name="parent-watchdog", daemon=True).start()


def _write_result(path: Path, payload: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        log.exception("写入训练结果失败：%s", path)


def _smoke(cfg, db, algorithm: str) -> None:
    """版本包校验 + 一次冒烟预测；在 worker 内做，避免父进程加载多套模型。"""
    from yyzj.core import bundle
    from yyzj.core.algorithm_spec import spec_of

    active = db.active_version(cfg.face.id, algorithm)
    if active is None:
        raise RuntimeError("训练完成后没有 active 版本")
    ok, reason = bundle.validate(cfg.models_dir, active["version"], cfg, algorithm)
    if not ok:
        raise RuntimeError(reason)
    plugin = spec_of(algorithm).load_plugin()
    model, _ = plugin.load(cfg.models_dir, active["version"])
    predictor = plugin.make_predictor(cfg, db, model, active["version"])
    values = predictor.predict_for_cut(db.max_cut(cfg.face.id))[0]
    if len(values) != int(cfg.face.n_supports):
        raise RuntimeError(f"冒烟预测返回 {len(values)} 个支架，与配置 {cfg.face.n_supports} 不一致")


def _progress_callback(store, job_id: int, algorithm: str):
    def _progress(stage, member, total_members, extra, **_):
        payload = {"stage": stage, "algorithm": algorithm, "member": member,
                   "members": total_members, **(extra or {})}
        if job_id > 0:
            if stage == "epoch":
                msg = (f"正在训练 {title(algorithm)}：成员 {member}/{total_members} "
                       f"epoch {extra.get('epoch')}/{extra.get('epochs')}")
            else:
                msg = f"正在训练 {title(algorithm)}：{stage}"
            try:
                store.update_job(job_id, message=msg)
            except Exception:
                pass
        return payload
    return _progress


def _run(args) -> dict:
    store = ConfigStore(args.config_db)
    cfg = load_config(store=store)
    setup_logging(cfg.var_dir, "trainer-worker", file=False)
    _watch_parent(int(args.parent_pid or 0))

    if args.face not in cfg.face_ids:
        raise RuntimeError(f"工作面 {args.face} 不在当前配置中，可能已被删除")
    fc = cfg.for_face(args.face)
    db = Db(fc.db_path)
    algorithm = args.algorithm or DEFAULT_MAIN
    job_id = int(args.job or 0)
    cancel = None
    if job_id > 0:
        cancel = lambda: bool((store.get_job(job_id) or {}).get("cancel_requested"))
        store.update_job(job_id, message=f"开始训练 {title(algorithm)}")
    db.add_event("started", {"job_id": job_id, "algorithm": algorithm,
                             "mode": args.mode, "message": f"开始训练 {title(algorithm)}"})

    result = {"algorithm": algorithm, "mode": args.mode, "ok": True,
              "created_at": now_text()}
    try:
        progress = _progress_callback(store, job_id, algorithm)
        if args.mode == "bootstrap":
            version = core.train_initial(
                fc, db, algorithm, force=bool(args.force), progress=progress,
                cancel=cancel, log=log.info,
            )
            _smoke(fc, db, algorithm)
            result.update({"version": version, "status": "skipped" if version is None else "active"})
            if version is None:
                active = db.active_version(fc.face.id, algorithm)
                result["version"] = active["version"] if active else None
            result["message"] = (f"{title(algorithm)} 已完成"
                                 if version else f"{title(algorithm)} 已有模型，跳过")
        else:
            settings = core.load_settings(fc, db)
            r = core.train_once(fc, db, args.mode, bool(settings["auto_promote"]),
                                algorithm=algorithm, log=log.info, cancel=cancel)
            core.prune_versions(fc, db, log=log.info, algorithm=algorithm)
            metrics = r.get("metrics") or {}
            result.update({"version": r["version"], "status": r["status"],
                           "metrics": metrics})
            result["message"] = (f"{r['version']} {r['status']}，"
                                 f"验证 MAE {metrics.get('holdout_mae', float('nan')):.3f}")
        db.add_event("finished", {"job_id": job_id, "algorithm": algorithm,
                                  "mode": args.mode, "message": result["message"],
                                  "version": result.get("version")})
    except core.WaitingForData as exc:
        result.update({"ok": True, "waiting": True, "message": str(exc)})
        db.add_event("waiting", {"job_id": job_id, "algorithm": algorithm,
                                 "mode": args.mode, "message": str(exc)})
    except Cancelled as exc:
        result.update({"ok": False, "cancelled": True,
                       "message": str(exc) or "任务已取消"})
        db.add_event("cancelled", {"job_id": job_id, "algorithm": algorithm,
                                   "mode": args.mode, "message": result["message"]})
    except Exception as exc:
        result.update({"ok": False, "message": str(exc), "error": str(exc)})
        db.add_event("failed", {"job_id": job_id, "algorithm": algorithm,
                                "mode": args.mode, "message": str(exc)})
        log.exception("%s 训练失败", title(algorithm))
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="单算法训练 worker（内部使用）")
    ap.add_argument("--config-db", required=True)
    ap.add_argument("--job", default="0")
    ap.add_argument("--face", required=True)
    ap.add_argument("--algorithm", default=DEFAULT_MAIN)
    ap.add_argument("--mode", choices=["bootstrap", "finetune", "full"], default="bootstrap")
    ap.add_argument("--result", required=True)
    ap.add_argument("--parent-pid", default="0")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    try:
        result = _run(args)
    except Exception as exc:
        traceback.print_exc()
        result = {"algorithm": args.algorithm, "mode": args.mode, "ok": False,
                  "message": str(exc), "error": str(exc), "created_at": now_text()}
    _write_result(Path(args.result), result)
    if result.get("cancelled"):
        return 2
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
