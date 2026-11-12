"""训练器命令行。

python -m yyzj.trainer bootstrap [--force] [--algorithm RF_LSTM]
                                        导入历史数据并训练初始模型
python -m yyzj.trainer daemon           守护进程：处理手动训练请求，按新增审核通过数据自动更新
python -m yyzj.trainer once [--mode full] [--algorithm RF_LSTM]
                                        立即训练一次

清空运行数据请用 `python run.py reset`（等价于删除整个 var/）。
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
import traceback

from yyzj.config import load_config
from yyzj.core import bundle
from yyzj.core.algorithms import DEFAULT_MAIN, enabled_algorithms, title
from yyzj.logs import setup_logging
from yyzj.storage.db import APPROVED, Db
from yyzj.trainer import core


HEARTBEAT_SECONDS = 600
# 同一算法在“等待数据”后至少隔这么久再自动重试，避免每 2 秒重训/刷日志
WAIT_COOLDOWN_SECONDS = 60


def log(msg):
    """训练器日志统一走 logging：控制台与 var/logs/trainer.log 同时可见。

    现场卡顿可能发生在训练器开始重训练之后，日志文件的时间戳便于和服务日志对照。
    """
    logging.getLogger("yyzj.trainer").info(msg)


def run_request(cfg, db, mode, settings, rid=None, algorithm: str = DEFAULT_MAIN) -> str:
    """执行一次训练请求，返回 done / waiting / failed（waiting 由 daemon 设置冷却）。"""
    db.add_event("train_progress", {"stage": "started", "mode": mode, "algorithm": algorithm,
                                    "message": f"开始{title(algorithm)}{'增量' if mode == 'finetune' else '全量'}训练"})
    if rid:
        db.update_train_request(rid, "running")
    try:
        r = core.train_once(cfg, db, mode, bool(settings["auto_promote"]), algorithm=algorithm, log=log)
        core.prune_versions(cfg, db, log=log, algorithm=algorithm)
        msg = f"{r['version']} {r['status']}，验证 MAE {r['metrics']['holdout_mae']:.3f}"
        if rid:
            db.update_train_request(rid, "done", msg)
        db.add_event("train_progress", {"stage": "finished", "mode": mode, "algorithm": algorithm,
                                       "message": msg, "result": r})
        return "done"
    except core.WaitingForData as e:
        # 数据还没到齐：记录等待，不当作训练失败（也保留手动请求的完成状态）
        log(f"{title(algorithm)} 跳过本轮：{e}")
        if rid:
            db.update_train_request(rid, "done", str(e))
        db.add_event("train_progress", {"stage": "waiting", "mode": mode, "algorithm": algorithm,
                                       "message": str(e)})
        return "waiting"
    except Exception as e:  # 训练失败不退出守护进程
        traceback.print_exc()
        if rid:
            db.update_train_request(rid, "failed", str(e))
        db.add_event("train_progress", {"stage": "failed", "mode": mode, "algorithm": algorithm,
                                       "message": str(e)})
        return "failed"


def bootstrap_enabled(cfg, db, log=log):
    """启动时为每个启用算法补一次 bootstrap；缺数据的算法只记录并跳过。

    返回 (启动的算法, [(跳过的算法, 原因)])，供守护进程日志与测试复用。
    """
    started: list[str] = []
    skipped: list[tuple[str, str]] = []
    for alg in enabled_algorithms(cfg):
        active = db.active_version(cfg.face.id, alg)
        # 版本记录存在不等于权重还在：打包/清理/换机后可能出现“active 指向空目录”，
        # 只看 active 会永远跳过，服务端于是长期加载失败。文件不全时强制重建。
        if active is not None and bundle.available(cfg.models_dir, active["version"]):
            started.append(alg)
            continue
        if active is not None:
            log(f"{title(alg)} 的 active 版本 {active['version']} 模型文件缺失，重新 bootstrap")
        else:
            log(f"{title(alg)} 没有 active 模型，尝试 bootstrap")
        try:
            version = core.bootstrap(cfg, db, log=log, force=active is not None, algorithm=alg)
        except Exception as e:      # 一个算法缺数据/训练失败不影响其他算法
            skipped.append((alg, str(e) or e.__class__.__name__))
            log(f"跳过 {title(alg)} 自举：{e}")
            continue
        if version:
            started.append(alg)
        else:
            skipped.append((alg, "无可用历史数据（请先导入历史宽表）"))
            log(f"{title(alg)} 自举未生成模型，跳过")
    return started, skipped


def daemon_multi(cfg, face_ids):
    """一个 trainer 进程按工作面串行处理；每个面独立 DB/模型/设置。"""
    runtimes = []
    for fid in face_ids:
        fc = cfg.for_face(fid)
        db = Db(fc.db_path)
        log(f"训练器启动 face={fid}（{fc.face.name or '-'}），本地库 {fc.db_path}，"
            f"启用算法 {', '.join(enabled_algorithms(fc))}")
        started, skipped = bootstrap_enabled(fc, db)
        log(f"face={fid} 启动的算法：" + (", ".join(started) or "无")
            + ("；跳过：" + "；".join(f"{a}（{why}）" for a, why in skipped) if skipped else ""))
        runtimes.append((fc, db))

    last_heartbeat = 0.0
    cooldown: dict[tuple[str, str], float] = {}
    while True:
        for fc, db in runtimes:
            try:
                settings = core.load_settings(fc, db)
                req = db.next_train_request()
                if req:
                    alg = req.get("algorithm") or DEFAULT_MAIN
                    log(f"face={fc.face.id} 处理手动训练请求 #{req['id']}（{alg} / {req['mode']}）")
                    cooldown.pop((fc.face.id, alg), None)
                    run_request(fc, db, req["mode"], settings, req["id"], algorithm=alg)
                    continue
                for alg in enabled_algorithms(fc):
                    key = (fc.face.id, alg)
                    if cooldown.get(key, 0.0) > time.time():
                        continue
                    mode = core.due_mode(fc, db, settings, algorithm=alg)
                    if mode:
                        log(f"face={fc.face.id} {title(alg)} 新增审核通过数据达到阈值，"
                            f"自动{'增量' if mode == 'finetune' else '全量'}训练")
                        outcome = run_request(fc, db, mode, settings, algorithm=alg)
                        if outcome == "waiting":
                            cooldown[key] = time.time() + WAIT_COOLDOWN_SECONDS
                        else:
                            cooldown.pop(key, None)
                        break
            except Exception:
                traceback.print_exc()
        now_ts = time.time()
        if now_ts - last_heartbeat >= HEARTBEAT_SECONDS:
            for fc, db in runtimes:
                for alg in enabled_algorithms(fc):
                    active = db.active_version(fc.face.id, alg)
                    if active:
                        n_new = db.count_status(fc.face.id, APPROVED, after_cut=active["train_to_cut"])
                        log(f"心跳 face={fc.face.id}：{title(alg)} {active['version']} "
                            f"训练截止 {active['train_to_cut']}，新增已通过 {n_new} 刀")
                    else:
                        log(f"心跳 face={fc.face.id}：{title(alg)} 没有 active 模型")
                log(f"心跳 face={fc.face.id}：待审 {db.count_status(fc.face.id, 'pending')} 刀")
            last_heartbeat = now_ts
        time.sleep(cfg.train.poll_seconds)


def _add_face_args(parser):
    parser.add_argument("--face", default=None, help="只处理指定工作面 id")
    parser.add_argument("--all", action="store_true", help="处理所有工作面")
    parser.add_argument("--faces-dir", default=None, help="工作面 profile 目录")


def main(argv=None):
    ap = argparse.ArgumentParser(description="训练器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bootstrap")
    b.add_argument("--force", action="store_true")
    b.add_argument("--algorithm", default=DEFAULT_MAIN, help="RF_LSTM（默认）")
    _add_face_args(b)
    d = sub.add_parser("daemon")
    _add_face_args(d)
    o = sub.add_parser("once")
    o.add_argument("--mode", choices=["finetune", "full"], default="finetune")
    o.add_argument("--algorithm", default=DEFAULT_MAIN, help="RF_LSTM（默认）")
    _add_face_args(o)
    args = ap.parse_args(argv)

    cfg = load_config(faces_dir=getattr(args, "faces_dir", None))
    setup_logging(cfg.var_dir, "trainer")
    if args.face and args.face not in cfg.face_ids:
        print(f"未知工作面：{args.face}；可选：{', '.join(cfg.face_ids)}")
        return 1
    face_ids = ([args.face] if args.face else
                (cfg.face_ids if (args.all or args.cmd == "daemon") else [cfg.app.default_face]))
    if args.cmd == "bootstrap":
        for fid in face_ids:
            fc = cfg.for_face(fid)
            db = Db(fc.db_path)
            try:
                core.bootstrap(fc, db, log=log, force=args.force, algorithm=args.algorithm)
            except Exception as e:
                log(f"face={fid} bootstrap 失败：{e}")
    elif args.cmd == "daemon":
        try:
            daemon_multi(cfg, face_ids)
        except KeyboardInterrupt:
            pass
    elif args.cmd == "once":
        for fid in face_ids:
            fc = cfg.for_face(fid)
            db = Db(fc.db_path)
            run_request(fc, db, args.mode, core.load_settings(fc, db), algorithm=args.algorithm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
