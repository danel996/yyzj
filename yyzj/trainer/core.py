"""训练流程：bootstrap（导入历史 + v0001）、一次训练迭代（冠军/挑战者）、清除仿真数据。"""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np

from yyzj.config import Config
from yyzj.core import bundle, bundle_hgb, data, evaluate, pb_hgb_model
from yyzj.core.algorithms import DEFAULT_MAIN, enabled_algorithms, title
from yyzj.core.quality import check_cut
from yyzj.storage.db import APPROVED, Db, now
from rf_lstm import bundle as rf_bundle, models


REVIEW_MODES = ("hybrid", "manual")
KEEP_VERSIONS = 20


class WaitingForData(RuntimeError):
    """5 分钟数据还没覆盖到验证窗口；不是训练失败，守护进程只记「等待 5 分钟数据」。"""


def settings_defaults(cfg: Config) -> dict:
    return {
        "review_mode": cfg.review.default_mode,
        "auto_promote": cfg.train.auto_promote,
        "train_every_n_cuts": cfg.train.train_every_n_cuts,
        "warn_mpa": cfg.alerts.warn_mpa,
        "danger_mpa": cfg.alerts.danger_mpa,
        # 面板勾选的算法集合（全局共享）；默认取 [algorithm] 的启用集合
        "algorithms": enabled_algorithms(cfg),
        # 内部状态：同一冠军下连续通过轮数（get_settings 只返回默认值里有的键）
        "promote_state": {"version": None, "streak": 0},
    }


def load_settings(cfg: Config, db: Db) -> dict:
    """读取运行设置。旧的 review_mode="auto" 按 hybrid 处理（auto 不再作为运行模式）。"""
    s = db.get_settings(settings_defaults(cfg))
    if s["review_mode"] not in REVIEW_MODES:
        s["review_mode"] = "hybrid"
    # 面板勾选只能落在当前配置启用的算法内：改了 [algorithm] 后，旧库里存的
    # algorithms 不会把已停用的算法带回前端。
    enabled = enabled_algorithms(cfg)
    picked = [a for a in (s.get("algorithms") or []) if a in enabled]
    s["algorithms"] = picked or enabled
    return s


def _ctx(cfg: Config, db: Db, algorithm: str, cuts: list[dict]):
    """按算法准备训练上下文：rf_lstm 用按刀矩阵，pb_hgb 用 5 分钟数据集。"""
    if algorithm == "rf_lstm":
        V, dt, inv = data.matrix_from_cuts(cuts, cfg, training=True)
        return {"n": len(V), "V": V, "dt": dt, "inv": inv}
    ds = pb_hgb_model.build_dataset(db, cfg, cuts)
    return {"n": len(ds), "ds": ds}


def _cut_at(algorithm: str, ctx: dict, cuts: list[dict], idx: int) -> int:
    return int(cuts[idx]["cut_no"]) if algorithm == "rf_lstm" else int(ctx["ds"].cut_nos[idx])


def _load_model(cfg: Config, algorithm: str, version: str):
    if algorithm == "rf_lstm":
        return rf_bundle.load(cfg.models_dir, version)[0]
    return bundle_hgb.load(cfg.models_dir, version)[0]


def _train(cfg: Config, algorithm: str, ctx: dict, first: int, mode: str, base, log=print):
    if algorithm == "rf_lstm":
        return models.train_ensemble(ctx["V"][:first], ctx["dt"][:first], cfg.train, base=base,
                                     log=log, inv=ctx["inv"][:first])
    return pb_hgb_model.train_hgb(ctx["ds"], cfg, holdout=len(ctx["ds"]) - first, log=log)[0]


def _refit(cfg: Config, algorithm: str, model, ctx: dict, log=print):
    if algorithm == "rf_lstm":
        return models.refit(model, ctx["V"], ctx["dt"], cfg.train, inv=ctx["inv"])
    return pb_hgb_model.refit_hgb(model, ctx["ds"], cfg, log=log, holdout=cfg.train.holdout_cuts)


def _score(algorithm: str, model, ctx: dict, first: int, cfg: Config):
    """验证窗口上的 (挑战者指标, 沿用上一刀基线指标, (实测, 预测))。"""
    if algorithm == "rf_lstm":
        yt, yp, pers = models.evaluate_on(model, ctx["V"], ctx["dt"], first, ctx["inv"])
    else:
        yt, yp, pers = pb_hgb_model.evaluate_on(model, ctx["ds"], first, cfg)
    return evaluate.metrics(yt, yp), evaluate.metrics(yt, pers), (yt, yp)


def _save(cfg, db, algorithm, model, version, status, mode, cuts, metrics, note, cdf=None, span=None):
    files = {}
    if cdf is not None:
        tmp = Path(tempfile.mkdtemp(dir=cfg.var_dir)) / "cdf.png"
        evaluate.save_cdf(*cdf, tmp, f"{version} 下一刀压力预测 相对误差 CDF")
        if tmp.exists():
            files["cdf.png"] = tmp
    includes_sim = any(c["source"] == "sim" for c in cuts)
    from_cut, to_cut = span or (cuts[0]["cut_no"], cuts[-1]["cut_no"])
    info = {"mode": mode, "train_from_cut": from_cut, "train_to_cut": to_cut,
            "includes_sim": includes_sim, "metrics": metrics, "created_at": now()}
    if algorithm == "rf_lstm":
        rf_bundle.save(model, cfg.models_dir, version, info, files)
    else:
        bundle_hgb.save(model, cfg.models_dir, version, info, files)
    for f in files.values():
        try:
            f.parent.rmdir()
        except OSError:
            pass
    db.add_version(version, cfg.face.id, status, mode, from_cut, to_cut, includes_sim,
                   metrics, note, algorithm=algorithm)


def _promote_state(cfg, db, algorithm) -> dict:
    state = load_settings(cfg, db).get("promote_state") or {}
    if "version" in state:          # 旧格式（只有 rf_lstm）
        state = {"rf_lstm": state}
    return state.get(algorithm) or {}


def _put_promote_state(cfg, db, algorithm, value: dict | None):
    state = load_settings(cfg, db).get("promote_state") or {}
    if "version" in state:
        state = {"rf_lstm": state}
    if value is None:
        state.pop(algorithm, None)
    else:
        state[algorithm] = value
    db.put_settings({"promote_state": state})


def _p5_covers_cuts(db: Db, face: str) -> bool:
    """5 分钟数据是否已经覆盖到最新一刀（没覆盖时 pb_hgb 只能等待，不是训练失败）。"""
    last = db.p5_last_ts(face)
    latest = db.recent_cuts(face, 1)
    if not last or not latest or not latest[0]["cut_time"]:
        return False
    return str(last) >= str(latest[0]["cut_time"])


def _import_history(cfg: Config, db: Db, log=print) -> None:
    tb = data.load_history(cfg)
    inserted, prev = 0, []
    for i in range(len(tb)):
        cut = {"cut_no": int(tb.cut_no[i]), "distance_m": float(tb.distance_m[i]), "cut_time": tb.cut_time[i],
               "values": [None if not np.isfinite(x) else float(x) for x in tb.values[i]]}
        qc = check_cut(cut["values"], prev[-5:], cut, cfg)
        inserted += db.insert_cut(cfg.face.id, cut["cut_no"], cut["distance_m"], cut["cut_time"], cut["values"],
                                  "real", "auto_approved", qc)
        prev.append(cut)
    log(f"导入历史 {len(tb)} 刀（新增 {inserted}）")


def _bootstrap_hgb(cfg: Config, db: Db, log=print) -> str | None:
    """pb_hgb 初始版本：p5 历史缺失时先按 [source5].history_dir 导入，再全量训练一次。

    没有 5 分钟历史（全新检出 / 现场尚未导出）时直接跳过并返回 None，
    由调用方决定是否继续；不能让整个训练器因为缺一个算法的数据而起不来。
    """
    face = cfg.face.id
    if db.p5_last_ts(face) is None:
        folder = cfg.path(cfg.source5.history_dir)
        files_a = list(folder.glob("压力数据*.xlsx")) if folder.exists() else []
        files_b = list(folder.glob("左后压力数据*.xlsx")) if folder.exists() else []
        if not files_a or not files_b:
            log(f"跳过 pb_hgb 自举：缺 5 分钟历史（{folder} 下没有「压力数据*.xlsx」/"
                f"「左后压力数据*.xlsx」；请先 python run.py p5-import --dir <目录>）")
            return None
        from yyzj.ingest.p5 import import_excel_dir
        log(f"本地库没有 5 分钟数据，先导入 {folder}")
        import_excel_dir(folder, db, cfg, log=log)
    cuts = [c for c in db.all_cuts(face) if c["status"] in APPROVED]
    if not cuts:
        raise RuntimeError("没有审核通过的历史刀，无法训练 pb_hgb")
    ds = pb_hgb_model.build_dataset(db, cfg, cuts, log=log)
    holdout = max(10, int(len(ds) * cfg.train.bootstrap_holdout_ratio))
    log(f"pb_hgb 离线评估：前 {len(ds) - holdout} 刀训练，后 {holdout} 刀测试")
    model, first = pb_hgb_model.train_hgb(ds, cfg, holdout=holdout, log=log)
    m, b, cdf = _score("pb_hgb", model, {"ds": ds}, first, cfg)
    log(f"测试集 MAE {m['mae']:.3f}（沿用上一刀基线 {b['mae']:.3f}），RMSE {m['rmse']:.3f}，"
        f"相对误差<10% {m['p10']:.1f}%")
    log("用全部 5 分钟数据补训")
    model = pb_hgb_model.refit_hgb(model, ds, cfg, log=log)
    version = db.next_version()
    metrics = {"holdout_mae": m["mae"], "holdout_rmse": m["rmse"], "holdout_p10": m["p10"],
               "holdout_p20": m["p20"], "baseline_mae": b["mae"], "holdout_cuts": int(len(ds) - first),
               "conformal_q": model.Q}
    _save(cfg, db, "pb_hgb", model, version, "candidate", "full", cuts, metrics,
          "40109 5 分钟历史初始模型", cdf, span=(int(ds.cut_from), int(ds.cut_to)))
    db.activate_version(face, version)
    db.add_event("model_updated", {"version": version, "algorithm": "pb_hgb", "metrics": metrics})
    log(f"pb_hgb 模型 {version} 已上线")
    return version


def bootstrap(cfg: Config, db: Db, log=print, force: bool = False, algorithm: str = DEFAULT_MAIN) -> str | None:
    """导入历史数据并训练初始版本；algorithm 决定训练 rf_lstm 还是 pb_hgb。"""
    face = cfg.face.id
    if db.active_version(face, algorithm) and not force:
        log(f"{title(algorithm)} 已存在 active 模型，跳过（--force 可重新训练）")
        return None
    if algorithm == "pb_hgb":
        return _bootstrap_hgb(cfg, db, log)
    if db.max_cut(face) == 0:
        _import_history(cfg, db, log)
    else:
        log(f"本地库已有 {db.max_cut(face)} 刀，跳过历史导入")

    cuts = db.all_cuts(face)
    ctx = _ctx(cfg, db, "rf_lstm", cuts)
    V = ctx["V"]
    split = int(len(V) * (1 - cfg.train.bootstrap_holdout_ratio))
    log(f"离线评估：前 {split} 刀训练，后 {len(V) - split} 刀测试")
    ens = models.train_ensemble(V[:split], ctx["dt"][:split], cfg.train, log=log, inv=ctx["inv"][:split])
    m, b, cdf = _score("rf_lstm", ens, ctx, split, cfg)
    log(f"测试集 MAE {m['mae']:.3f}（沿用上一刀基线 {b['mae']:.3f}），RMSE {m['rmse']:.3f}，"
        f"相对误差<10% {m['p10']:.1f}%")
    log("用全部历史数据补训")
    ens = models.refit(ens, V, ctx["dt"], cfg.train, inv=ctx["inv"])
    version = db.next_version()
    metrics = {"holdout_mae": m["mae"], "holdout_rmse": m["rmse"], "holdout_p10": m["p10"],
               "holdout_p20": m["p20"], "baseline_mae": b["mae"], "holdout_cuts": len(V) - split}
    _save(cfg, db, "rf_lstm", ens, version, "candidate", "full", cuts, metrics, "40109 历史数据初始模型", cdf)
    db.activate_version(face, version)
    db.add_event("model_updated", {"version": version, "algorithm": "rf_lstm", "metrics": metrics})
    log(f"模型 {version} 已上线")
    return version


def train_once(cfg: Config, db: Db, mode: str, auto_promote: bool, algorithm: str = DEFAULT_MAIN,
               log=print) -> dict:
    """训练一个挑战者并与同一算法的当前版本比较。mode: finetune | full。

    验证窗口固定为最近 holdout_cuts 刀，训练只用其之前的数据；窗口内必须全部是当前版本
    训练截止之后的新数据，否则这两个模型都没见过这段、比较才有意义（见 README 2.6）。

    通过条件（两条同时满足）：
      challenger_mae <= champion_mae × (1 + promote_tolerance)
      challenger_mae <= persistence_mae × (1 - baseline_margin)
    上线条件：同一挑战者连续 promote_min_rounds 轮通过。
    """
    face, tc = cfg.face.id, cfg.train
    active = db.active_version(face, algorithm)
    if active is None:
        raise RuntimeError(f"没有 {title(algorithm)} 的 active 模型，请先运行 bootstrap --algorithm {algorithm}")
    cuts = db.all_cuts(face)
    last_ok = max((i for i, c in enumerate(cuts) if c["status"] in APPROVED), default=-1)
    cuts = cuts[:last_ok + 1]
    if tc.train_window_cuts > 0:
        cuts = cuts[-tc.train_window_cuts:]
    if algorithm == "pb_hgb":
        last_ts, latest = db.p5_last_ts(face), db.recent_cuts(face, 1)
        if not _p5_covers_cuts(db, face):
            raise WaitingForData(f"等待 5 分钟数据（截止 {last_ts or '无'}，"
                                 f"最新刀 {latest[0]['cut_time'] if latest else '无'}）")
    ctx = _ctx(cfg, db, algorithm, cuts)
    T = ctx["n"]
    H = tc.holdout_cuts
    if T - H < 50:
        raise WaitingForData(f"等待更多数据：可用 {T} 刀，至少需要 {H + 50} 刀才能留出 {H} 刀验证")
    first = T - H
    from_cut, to_cut = _cut_at(algorithm, ctx, cuts, first), _cut_at(algorithm, ctx, cuts, T - 1)
    if from_cut <= active["train_to_cut"]:
        raise WaitingForData(f"验证窗口（第 {from_cut}–{to_cut} 刀）未完全落在当前版本训练截止"
                             f"（第 {active['train_to_cut']} 刀）之后，等待新数据")
    log(f"{title(algorithm)} {'增量' if mode == 'finetune' else '全量'}训练：训练 {first} 刀，"
        f"验证最近 {H} 刀（第 {from_cut}–{to_cut} 刀）")

    champ = _load_model(cfg, algorithm, active["version"])
    # rf_lstm 微调需要独立副本，避免改动冠军权重；pb_hgb 无 partial_fit，按全量重训
    base = None
    if mode == "finetune":
        if algorithm == "rf_lstm":
            base = _load_model(cfg, algorithm, active["version"])
        else:
            log(f"{title(algorithm)} 不支持增量，按全量重训")
    ch = _train(cfg, algorithm, ctx, first, mode, base, log)
    mc, mb, cdf = _score(algorithm, ch, ctx, first, cfg)
    ma, _, _ = _score(algorithm, champ, ctx, first, cfg)
    vs_champion = mc["mae"] <= ma["mae"] * (1 + tc.promote_tolerance)
    vs_baseline = mc["mae"] <= mb["mae"] * (1 - tc.baseline_margin)
    passed = vs_champion and vs_baseline
    log(f"挑战者 MAE {mc['mae']:.3f}，当前 {active['version']} {ma['mae']:.3f}，基线 {mb['mae']:.3f} → "
        f"{'通过' if passed else '未通过'}"
        f"（对比当前版本 {'✓' if vs_champion else '✗'}，优于基线 {tc.baseline_margin:.0%} "
        f"{'✓' if vs_baseline else '✗'}）")

    metrics = {"holdout_mae": mc["mae"], "holdout_rmse": mc["rmse"], "holdout_p10": mc["p10"],
               "holdout_p20": mc["p20"], "baseline_mae": mb["mae"], "champion_mae": ma["mae"],
               "champion_version": active["version"], "holdout_cuts": H,
               "holdout_from_cut": from_cut, "holdout_to_cut": to_cut}
    version = db.next_version()
    cuts_span = (_cut_at(algorithm, ctx, cuts, 0), _cut_at(algorithm, ctx, cuts, T - 1))
    includes_sim = any(c["source"] == "sim" for c in cuts)
    if not passed:
        db.add_version(version, face, "rejected", mode, *cuts_span, includes_sim, metrics,
                       "未同时满足：不差于当前版本 2%、优于基线 3%", algorithm=algorithm)
        _put_promote_state(cfg, db, algorithm, None)
        return {"version": version, "status": "rejected", "metrics": metrics, "algorithm": algorithm}

    ch = _refit(cfg, algorithm, ch, ctx, log)
    _save(cfg, db, algorithm, ch, version, "candidate", mode, cuts, metrics, None, cdf)

    # 连续通过计数：每轮都是新版本号，所以按“同一冠军 + 同一训练方式”计数——
    # 连续两轮在同一冠军之上跑赢才算通过；冠军被替换、被回滚或任一轮失败都清零。
    key = f"{active['version']}|{mode}"
    state = _promote_state(cfg, db, algorithm)
    streak = int(state.get("streak", 0)) + 1 if state.get("version") == key else 1
    _put_promote_state(cfg, db, algorithm, {"version": key, "streak": streak})

    status = "candidate"
    if streak >= tc.promote_min_rounds and auto_promote:
        db.activate_version(face, version)
        status = "active"
        _put_promote_state(cfg, db, algorithm, None)
        db.add_event("model_updated", {"version": version, "algorithm": algorithm, "metrics": metrics})
        log(f"模型 {version}（{title(algorithm)}）连续第 {streak} 轮通过，已自动上线")
    else:
        log(f"模型 {version} 第 {streak}/{tc.promote_min_rounds} 轮通过，"
            f"{'等待下一轮确认' if streak < tc.promote_min_rounds else '待大屏确认上线'}")
    metrics["promote_streak"] = streak
    return {"version": version, "status": status, "metrics": metrics, "streak": streak,
            "algorithm": algorithm}


def prune_versions(cfg: Config, db: Db, log=print, algorithm: str | None = None) -> list[str]:
    """清理旧版本目录：保留最近 KEEP_VERSIONS 个 + 所有非仿真版本 + 当前 active 版本。

    传 algorithm 时只在该算法的版本内计算保留集（冠军/挑战者各自独立）；
    只删模型文件，meta.json 与 train_requests 记录保留；已清理的版本不能被重新上线。
    """
    face, md = cfg.face.id, cfg.models_dir
    versions = db.list_versions(face, algorithm)          # 按版本号倒序
    active = db.active_version(face, algorithm) if algorithm else db.active_version(face)
    keep = {v["version"] for v in versions[:KEEP_VERSIONS]}
    keep |= {v["version"] for v in versions if not v["includes_sim"]}
    if active:
        keep.add(active["version"])
    gone = [v["version"] for v in versions if v["version"] not in keep and bundle.strip(md, v["version"])]
    if gone:
        log(f"清理旧版本模型文件：{', '.join(gone)}（meta.json 保留）")
    return gone


def due_mode(cfg: Config, db: Db, settings: dict, algorithm: str = DEFAULT_MAIN) -> str | None:
    """自动触发判断：新增审核通过刀数达到阈值 → finetune；距上次全量超过 full_retrain_hours → full。"""
    face = cfg.face.id
    active = db.active_version(face, algorithm)
    if active is None:
        return None
    versions = db.list_versions(face, algorithm)
    # 已驳回的版本只留记录，不算“训练过”：否则一次失败会把它覆盖到的数据永久耗掉，
    # 之后要等整整 train_every_n_cuts 刀新数据才会再试。
    last_try = max((v["train_to_cut"] for v in versions if v["status"] != "rejected"),
                   default=active["train_to_cut"])
    n_new = db.count_status(face, APPROVED, after_cut=last_try)
    if n_new < max(1, int(settings["train_every_n_cuts"])):
        return None
    if algorithm == "pb_hgb":
        # 5 分钟数据要真正覆盖到验证窗口：cuts 表里的新刀如果没有 p5，
        # 不能算作可训练的新数据，否则 train_once 每轮拒绝、守护进程每 2 秒重试一次。
        if not _p5_covers_cuts(db, face):
            return None
        holdout = int(cfg.train.holdout_cuts)
        cut_nos = pb_hgb_model.valid_target_cuts(db, cfg)
        if len(cut_nos) < holdout + pb_hgb_model.MIN_TRAIN_CUTS:
            return None
        if int(cut_nos[len(cut_nos) - holdout]) <= int(active["train_to_cut"]):
            return None
    fulls = [v["created_at"] for v in versions if v["mode"] == "full" and v["status"] != "rejected"]
    if fulls:
        # 历史数据有 "YYYY-MM-DD HH:MM:SS" 与 "YYYY-MM-DDTHH:MM:SS" 两种写法，
        # fromisoformat 两种都能解析；写入统一走 storage.db.now()。
        age_h = (datetime.now() - datetime.fromisoformat(max(fulls))).total_seconds() / 3600
        if age_h >= cfg.train.full_retrain_hours:
            return "full"
    return "finetune"


def purge_sim(cfg: Config, db: Db, log=print) -> dict:
    """删除仿真数据及用仿真数据训练的模型版本；若当前版本被删，回退到最新的非仿真版本。

    命令行入口已移除，对接现场前统一用 `python run.py reset` 清空整个 var/。
    保留本函数供脚本与测试直接调用。
    """
    face = cfg.face.id
    n_cuts = db.delete_cuts_by_source(face, "sim")
    gone = [v["version"] for v in db.list_versions(face) if v["includes_sim"]]
    for v in gone:
        bundle.remove(cfg.models_dir, v)
    db.delete_versions(gone)
    active = db.active_version(face)
    if active is None:
        keep = [v for v in db.list_versions(face) if v["status"] != "rejected"]
        if keep:
            db.activate_version(face, keep[0]["version"])
            active = db.active_version(face)
    log(f"删除仿真数据 {n_cuts} 刀、模型版本 {len(gone)} 个；当前版本 {active['version'] if active else '无'}")
    if active:
        db.add_event("model_updated", {"version": active["version"], "metrics": active["metrics"]})
    return {"cuts": n_cuts, "versions": gone, "active": active["version"] if active else None}
