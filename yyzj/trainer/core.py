"""训练流程：bootstrap（导入历史 + v0001）、一次训练迭代（冠军/挑战者）、清除仿真数据。"""
from __future__ import annotations

import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np

from yyzj.config import Config
from yyzj.core import bundle, data, evaluate
from yyzj.core.algorithms import DEFAULT_MAIN, enabled_algorithms, title
from yyzj.core.algorithm_spec import spec_of
from yyzj.core.cancel import Cancelled
from yyzj.core.quality import check_cut
from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_WARMUP_BINS)
from yyzj.storage.db import APPROVED, Db, now


def _check_cancel(cancel=None):
    if cancel is not None and cancel():
        raise Cancelled("任务已请求取消")


REVIEW_MODES = ("hybrid", "manual")
KEEP_VERSIONS = 20
SYNTHETIC_SOURCES = ("sim", "mock")


class WaitingForData(RuntimeError):
    """数据还没到齐；不是训练失败，守护进程只记录等待。"""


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


def _plugin(algorithm: str):
    """加载算法包的统一 plugin 接口（导入缓存由 importlib 负责）。"""
    return spec_of(algorithm).load_plugin()


def _algo_cuts(algorithm: str, cuts: list[dict]) -> list[dict]:
    """是否只用审核通过的刀由算法元数据声明。"""
    if spec_of(algorithm).approved_only:
        return [c for c in cuts if c["status"] in APPROVED]
    return cuts


def _confirmed_cuts(db: Db, face: str, cuts: list[dict]) -> list[dict]:
    """训练门禁：burn-in 期间只使用已确认编号的刀；确认后不再过滤。"""
    state = db.get_numbering(face)
    if state.get("numbering_confirmed"):
        return cuts
    until = int(state.get("confirmed_until_cut") or 0)
    return [c for c in cuts if int(c["cut_no"]) <= until]


def _ctx(cfg: Config, db: Db, algorithm: str, cuts: list[dict]):
    """按算法准备训练上下文。"""
    return _plugin(algorithm).build_ctx(cfg, db, cuts)


def _cut_at(algorithm: str, ctx: dict, cuts: list[dict], idx: int) -> int:
    use = ctx.get("cuts") or cuts
    return int(use[idx]["cut_no"])


def _load_model(cfg: Config, algorithm: str, version: str):
    return _plugin(algorithm).load(cfg.models_dir, version)[0]


def _train(cfg: Config, algorithm: str, ctx: dict, first: int, mode: str, base, log=print):
    return _plugin(algorithm).train(cfg, ctx, first, mode, base=base, log=log)


def _refit(cfg: Config, algorithm: str, model, ctx: dict, log=print):
    return _plugin(algorithm).refit(cfg, model, ctx, log=log)


def _score(algorithm: str, model, ctx: dict, first: int, cfg: Config):
    """验证窗口上的 (挑战者指标, 沿用上一刀基线指标, (实测, 预测))。"""
    yt, yp, pers = _plugin(algorithm).evaluate(cfg, model, ctx, first)
    return evaluate.metrics(yt, yp), evaluate.metrics(yt, pers), (yt, yp)


def _save(cfg, db, algorithm, model, version, status, mode, cuts, metrics, note, cdf=None, span=None):
    files = {}
    if cdf is not None:
        tmp = Path(tempfile.mkdtemp(dir=cfg.var_dir)) / "cdf.png"
        evaluate.save_cdf(*cdf, tmp, f"{version} 下一刀压力预测 相对误差 CDF")
        if tmp.exists():
            files["cdf.png"] = tmp
    includes_sim = any(c["source"] in SYNTHETIC_SOURCES for c in cuts)
    from_cut, to_cut = span or (cuts[0]["cut_no"], cuts[-1]["cut_no"])
    info = {"mode": mode, "train_from_cut": from_cut, "train_to_cut": to_cut,
            "includes_sim": includes_sim, "metrics": metrics, "created_at": now(),
            "face_id": cfg.face.id, "n_supports": int(cfg.face.n_supports),
            "support_spacing_m": (float(cfg.face.support_spacing_m)
                                  if cfg.face.support_spacing_m is not None else None),
            "advance_step_m": float(cfg.face.step_m),
            "feature_version": bundle.FEATURE_VERSION}
    # 记录切刀生成口径：旧模型没有这些键时加载仍兼容，新模型必须与当前面一致。
    recognizer = getattr(cfg, "recognizer", None)
    if recognizer is not None:
        info.update({
            "decision_minutes": int(getattr(recognizer, "decision_minutes", 5)),
            "pressure_min": float(getattr(recognizer, "pressure_min", 0.0)),
            "pressure_max": float(getattr(recognizer, "pressure_max", 85.0)),
            "fill_value": float(getattr(recognizer, "fill_value", 30.0)),
            "warmup_bins": int(RECOGNIZER_WARMUP_BINS),
            "bins_window": int(RECOGNIZER_BINS_WINDOW),
        })
    _plugin(algorithm).save(model, cfg.models_dir, version, info, files)
    for f in files.values():
        try:
            f.parent.rmdir()
        except OSError:
            pass
    db.add_version(version, cfg.face.id, status, mode, from_cut, to_cut, includes_sim,
                   metrics, note, algorithm=algorithm)


def _promote_key(algorithm: str) -> str:
    return f"promote_state:{algorithm}"


def _legacy_promote_state(db: Db, algorithm: str) -> dict:
    """读取旧版单个 promote_state 字典；并发训练后不再写回这个 key。"""
    state = db.get_settings({"promote_state": {}}).get("promote_state") or {}
    if "version" in state:          # 旧格式（只有 RF_LSTM）
        state = {"RF_LSTM": state}
    elif "rf_lstm" in state:        # 旧算法标识，归一化到 RF_LSTM
        state = {("RF_LSTM" if k == "rf_lstm" else k): v for k, v in state.items()}
    return state.get(algorithm) or {}


def _promote_state(cfg, db, algorithm) -> dict:
    key = _promote_key(algorithm)
    raw = db.get_settings({key: None}).get(key)
    if raw is not None:
        return raw or {}
    return _legacy_promote_state(db, algorithm)


def _put_promote_state(cfg, db, algorithm, value: dict | None):
    # 每个算法独立 key，避免四个训练进程同时读改写同一个 JSON 时丢更新。
    # 用空字典表示“已清零”，不要删除 key，否则会回退到旧版 promote_state。
    key = _promote_key(algorithm)
    db.put_settings({key: value or {}})


def _import_history(cfg: Config, db: Db, log=print, *, trust_history: bool = False,
                    reimport: bool = False, cancel=None) -> dict:
    """读取并导入历史表；返回 HistoryInfo 字典。

    - 默认按 check_cut() 结果写 auto_approved / pending；
    - trust_history=True 时全部 auto_approved；
    - reimport=True 时按刀号覆盖旧记录。
    """
    table, info = data.load_history_file(
        cfg.path(cfg.face.history_xlsx),
        n_supports=int(cfg.face.n_supports),
        support_spacing_m=cfg.face.support_spacing_m,
    )
    errors = [i for i in info.issues if i.get("level") == "error"]
    if errors:
        raise ValueError("历史数据体检未通过：" + "；".join(i["message"] for i in errors))
    if (info.support_spacing_m is not None and cfg.face.support_spacing_m is not None
            and abs(float(info.support_spacing_m) - float(cfg.face.support_spacing_m))
            > max(0.02, float(cfg.face.support_spacing_m) * 0.02)):
        raise ValueError(f"历史支架间距 {info.support_spacing_m:g} 与工作面 "
                         f"{float(cfg.face.support_spacing_m):g} 不一致")
    if (info.step_m is not None
            and abs(float(info.step_m) - float(cfg.face.step_m))
            > max(0.05, float(cfg.face.step_m) * 0.05)):
        raise ValueError(f"历史推进步距 {info.step_m:g} 与工作面 {float(cfg.face.step_m):g} 不一致")

    inserted, approved = 0, 0
    prev = []
    for i in range(len(table)):
        if i % 50 == 0:
            _check_cancel(cancel)
        values = [None if not np.isfinite(x) else float(x) for x in table.values[i]]
        distance = float(table.distance_m[i]) if np.isfinite(table.distance_m[i]) else None
        cut = {"cut_no": int(table.cut_no[i]), "distance_m": distance,
               "cut_time": table.cut_time[i], "values": values}
        qc = check_cut(values, prev[-5:], cut, cfg)
        status = "auto_approved" if (trust_history or qc["ok"]) else "pending"
        if status in APPROVED:
            approved += 1
        if reimport:
            existing = db.get_cut(cfg.face.id, cut["cut_no"])
            if existing is not None and existing.get("reviewer"):
                # 已人工审核的刀默认不覆盖，避免重导入破坏审核结论
                log(f"跳过已人工审核的第 {cut['cut_no']} 刀（重导入不覆盖）")
                prev.append(cut)
                continue
            db.upsert_cut(cfg.face.id, cut["cut_no"], distance, cut["cut_time"], values,
                          "real", status, qc, qc.get("excluded"))
        else:
            inserted += db.insert_cut(cfg.face.id, cut["cut_no"], distance, cut["cut_time"], values,
                                      "real", status, qc, qc.get("excluded"))
        prev.append(cut)
    # 历史数据是可信来源：导入后把编号确认水位推到历史末刀；
    # 现场新刀（> 该水位）在操作员点“确认编号无误”之前不进训练。
    face = cfg.face.id
    max_cut = db.max_cut(face)
    last = db.recent_cuts(face, 1)
    last_dist = float(last[0]["distance_m"] or 0.0) if last else 0.0
    cur = db.get_numbering(face)
    until = max(int(cur.get("confirmed_until_cut") or 0),
                int(table.cut_no[-1]) if len(table) else 0)
    fields = {"confirmed_until_cut": until}
    next_cut = cur.get("next_cut_no")
    if not next_cut or int(next_cut) <= max_cut:
        fields.update(next_cut_no=max_cut + 1,
                      next_distance_m=round(last_dist + float(cfg.face.step_m), 4))
    db.set_numbering(face, **fields)
    meta = info.as_dict()
    meta["approved_cut_count"] = approved
    store = getattr(cfg, "store", None)
    if store is not None:
        store.set_history_meta(cfg.face.id, meta)
    log(f"导入历史 {len(table)} 刀（新增 {inserted}，通过 {approved}）")
    return meta


def prepare_history(cfg: Config, db: Db, log=print, *, trust_history: bool = False,
                    reimport: bool = False, cancel=None) -> dict | None:
    """导入历史数据；已有数据时跳过。

    bootstrap 任务在父进程里只调用一次，随后四个算法 worker 只训练、不再导入；
    避免并发重复插入和多个进程同时读大 xlsx。
    """
    _check_cancel(cancel)
    face = cfg.face.id
    if db.max_cut(face) == 0 or reimport:
        return _import_history(cfg, db, log, trust_history=trust_history,
                               reimport=reimport, cancel=cancel)
    log(f"本地库已有 {db.max_cut(face)} 刀，跳过历史导入")
    return None


def train_initial(cfg: Config, db: Db, algorithm: str = DEFAULT_MAIN, *,
                  force: bool = False, progress=None, cancel=None,
                  log=print) -> str | None:
    """在历史数据已导入的前提下训练一个算法的初始版本。

    这个函数不导入历史，可以在独立 worker 子进程中调用；bootstrap 和并行
    调度共用它。PINN 默认按面训练，只有显式迁移时才导入旧包。
    """
    _check_cancel(cancel)
    face = cfg.face.id
    if db.active_version(face, algorithm) and not force:
        log(f"{title(algorithm)} 已存在 active 模型，跳过（--force 可重新训练）")
        return None
    if algorithm == "PINN":
        approved = int(db.count_status(face, APPROVED))
        if approved < int(cfg.pinn.min_cuts):
            raise RuntimeError(f"PINN 至少需要 {cfg.pinn.min_cuts} 刀审核通过数据，当前 {approved}")

    cuts = _algo_cuts(algorithm, _confirmed_cuts(db, face, db.all_cuts(face)))
    plugin = _plugin(algorithm)
    if hasattr(plugin, "bootstrap_import") and getattr(cfg.pinn, "migrate_pretrained", False):
        version = db.next_version()
        bundle, info = plugin.bootstrap_import(cfg, db, cfg.models_dir, version, log=log)
        metrics = info.get("metrics") or {}
        span = (int(info["train_from_cut"]), int(info["train_to_cut"]))
        db.add_version(version, face, "candidate", "full", *span, bool(info.get("includes_sim")),
                       metrics, info.get("note"), algorithm=algorithm)
        db.activate_version(face, version)
        db.add_event("model_updated", {"version": version, "algorithm": algorithm, "metrics": metrics})
        log(f"{title(algorithm)} 模型 {version} 已上线")
        return version

    ctx = _ctx(cfg, db, algorithm, cuts)
    if progress is not None:
        ctx["progress"] = progress
    if cancel is not None:
        ctx["cancel"] = cancel
    T = ctx["n"]
    split = int(T * (1 - cfg.train.bootstrap_holdout_ratio))
    log(f"离线评估：前 {split} 刀训练，后 {T - split} 刀测试")
    model = _train(cfg, algorithm, ctx, split, "full", None, log)
    _check_cancel(cancel)
    m, b, cdf = _score(algorithm, model, ctx, split, cfg)
    _check_cancel(cancel)
    log(f"测试集 MAE {m['mae']:.3f}（沿用上一刀基线 {b['mae']:.3f}），RMSE {m['rmse']:.3f}，"
        f"相对误差<10% {m['p10']:.1f}%")
    log("用全部历史数据补训")
    model = _refit(cfg, algorithm, model, ctx, log)
    _check_cancel(cancel)
    version = db.next_version()
    metrics = {"holdout_mae": m["mae"], "holdout_rmse": m["rmse"], "holdout_p10": m["p10"],
               "holdout_p20": m["p20"], "baseline_mae": b["mae"], "holdout_cuts": T - split}
    _save(cfg, db, algorithm, model, version, "candidate", "full", ctx.get("cuts", cuts),
          metrics, f"{cfg.face.id} 历史数据初始模型", cdf)
    db.activate_version(face, version)
    db.add_event("model_updated", {"version": version, "algorithm": algorithm, "metrics": metrics})
    log(f"模型 {version} 已上线")
    return version


def bootstrap(cfg: Config, db: Db, log=print, force: bool = False, algorithm: str = DEFAULT_MAIN,
              *, trust_history: bool = False, reimport: bool = False, progress=None,
              cancel=None) -> str | None:
    """导入历史数据并训练/导入初始版本（单算法兼容入口）。

    UI 的并行 bootstrap 会先调用 prepare_history，再对每个算法调用
    train_initial；本函数保留给 CLI 和旧的单算法调用。
    """
    prepare_history(cfg, db, log, trust_history=trust_history,
                    reimport=reimport, cancel=cancel)
    return train_initial(cfg, db, algorithm, force=force, progress=progress,
                         cancel=cancel, log=log)


def train_once(cfg: Config, db: Db, mode: str, auto_promote: bool, algorithm: str = DEFAULT_MAIN,
               log=print, cancel=None) -> dict:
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
    cuts = _confirmed_cuts(db, face, db.all_cuts(face))
    last_ok = max((i for i, c in enumerate(cuts) if c["status"] in APPROVED), default=-1)
    cuts = cuts[:last_ok + 1]
    if tc.train_window_cuts > 0:
        cuts = cuts[-tc.train_window_cuts:]
    cuts = _algo_cuts(algorithm, cuts)
    ctx = _ctx(cfg, db, algorithm, cuts)
    if cancel is not None:
        ctx["cancel"] = cancel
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
    # 微调需要独立副本，避免改动冠军权重
    base = None
    if mode == "finetune":
        base = _load_model(cfg, algorithm, active["version"])
    ch = _train(cfg, algorithm, ctx, first, mode, base, log)
    _check_cancel(cancel)
    mc, mb, cdf = _score(algorithm, ch, ctx, first, cfg)
    _check_cancel(cancel)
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
    used_cuts = ctx.get("cuts", cuts)
    includes_sim = any(c["source"] in SYNTHETIC_SOURCES for c in used_cuts)
    if not passed:
        db.add_version(version, face, "rejected", mode, *cuts_span, includes_sim, metrics,
                       "未同时满足：不差于当前版本 2%、优于基线 3%", algorithm=algorithm)
        _put_promote_state(cfg, db, algorithm, None)
        return {"version": version, "status": "rejected", "metrics": metrics, "algorithm": algorithm}

    ch = _refit(cfg, algorithm, ch, ctx, log)
    _check_cancel(cancel)
    _save(cfg, db, algorithm, ch, version, "candidate", mode, used_cuts, metrics, None, cdf)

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
    只删模型文件，meta.json 记录保留；已清理的版本不能被重新上线。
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
    if not spec_of(algorithm).auto_train:
        return None          # 预训练权重版本，不参与自动重训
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
    n_cuts = sum(db.delete_cuts_by_source(face, src) for src in SYNTHETIC_SOURCES)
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
