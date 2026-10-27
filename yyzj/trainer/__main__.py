"""训练器命令行。

python -m yyzj.trainer bootstrap [--force]   导入 40109 历史数据并训练初始模型
python -m yyzj.trainer daemon                守护进程：处理手动训练请求，按新增审核通过数据自动更新
python -m yyzj.trainer once [--mode full]    立即训练一次

清空运行数据请用 `python run.py reset`（等价于删除整个 var/）。
"""
from __future__ import annotations

import argparse
import sys
import time
import traceback

from yyzj.config import load_config
from yyzj.storage.db import APPROVED, Db
from yyzj.trainer import core


HEARTBEAT_SECONDS = 600


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run_request(cfg, db, mode, settings, rid=None):
    db.add_event("train_progress", {"stage": "started", "mode": mode, "message": f"开始{'增量' if mode == 'finetune' else '全量'}训练"})
    if rid:
        db.update_train_request(rid, "running")
    try:
        r = core.train_once(cfg, db, mode, bool(settings["auto_promote"]), log=log)
        core.prune_versions(cfg, db, log=log)
        msg = f"{r['version']} {r['status']}，验证 MAE {r['metrics']['holdout_mae']:.3f}"
        if rid:
            db.update_train_request(rid, "done", msg)
        db.add_event("train_progress", {"stage": "finished", "mode": mode, "message": msg, "result": r})
    except Exception as e:  # 训练失败不退出守护进程
        traceback.print_exc()
        if rid:
            db.update_train_request(rid, "failed", str(e))
        db.add_event("train_progress", {"stage": "failed", "mode": mode, "message": str(e)})


def daemon(cfg, db):
    log(f"训练器启动，本地库 {cfg.db_path}")
    if db.active_version(cfg.face.id) is None:
        core.bootstrap(cfg, db, log=log)
    last_heartbeat = 0.0
    while True:
        try:
            settings = core.load_settings(cfg, db)
            req = db.next_train_request()
            if req:
                log(f"处理手动训练请求 #{req['id']}（{req['mode']}）")
                run_request(cfg, db, req["mode"], settings, req["id"])
                continue
            mode = core.due_mode(cfg, db, settings)
            if mode:
                log(f"新增审核通过数据达到阈值，自动{'增量' if mode == 'finetune' else '全量'}训练")
                run_request(cfg, db, mode, settings)
                continue
            now_ts = time.time()
            if now_ts - last_heartbeat >= HEARTBEAT_SECONDS:
                active = db.active_version(cfg.face.id)
                if active:
                    n_new = db.count_status(cfg.face.id, APPROVED, after_cut=active["train_to_cut"])
                    n_pending = db.count_status(cfg.face.id, "pending")
                    log(f"心跳：模型 {active['version']} 训练截止 {active['train_to_cut']}，"
                        f"新增已通过 {n_new} 刀，待审 {n_pending} 刀")
                else:
                    log("心跳：没有 active 模型")
                last_heartbeat = now_ts
        except Exception:
            traceback.print_exc()
        time.sleep(cfg.train.poll_seconds)


def main(argv=None):
    ap = argparse.ArgumentParser(description="训练器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--force", action="store_true")
    sub.add_parser("daemon")
    o = sub.add_parser("once")
    o.add_argument("--mode", choices=["finetune", "full"], default="finetune")
    args = ap.parse_args(argv)

    cfg = load_config()
    db = Db(cfg.db_path)
    if args.cmd == "bootstrap":
        core.bootstrap(cfg, db, log=log, force=args.force)
    elif args.cmd == "daemon":
        try:
            daemon(cfg, db)
        except KeyboardInterrupt:
            pass
    elif args.cmd == "once":
        run_request(cfg, db, args.mode, core.load_settings(cfg, db))
    return 0


if __name__ == "__main__":
    sys.exit(main())
