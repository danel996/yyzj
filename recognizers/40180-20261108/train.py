"""按面训练切刀识别模型：门槛检查 → 数据集 → ExtraTrees → 回放对比 → 保存候选版本。"""
from __future__ import annotations

import json
import logging
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesClassifier
from sklearn.metrics import f1_score
from sklearn.model_selection import TimeSeriesSplit

from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_WARMUP_BINS)
from yyzj.ingest.recognizer import registry

from .dataset import build_dataset

# 本识别器 ID（目录名）；面版本、启用记录都按它隔离
REC_ID = Path(__file__).resolve().parent.name

log = logging.getLogger("yyzj.recognizer.train")

CANDIDATE = "candidate"
ACTIVE = "active"
ARCHIVED = "archived"


class WaitingForData(RuntimeError):
    """确认数据还不足以训练；不是失败，只记录还差多少。"""

    def __init__(self, message: str, missing: dict | None = None):
        self.missing = missing or {}
        super().__init__(message)


def _check_cancel(cancel):
    if cancel is not None and cancel():
        from yyzj.core.cancel import Cancelled
        raise Cancelled("任务已请求取消")


def _best_threshold(y: np.ndarray, proba: np.ndarray) -> float:
    """在训练/验证折上按 F1 选择阈值；样本太少时回落到 0.5。"""
    if len(y) == 0 or len(set(y.tolist())) < 2:
        return 0.5
    values = np.unique(np.round(proba, 4))
    if len(values) > 160:
        values = values[np.linspace(0, len(values) - 1, 160).astype(int)]
    best_t, best_f1 = 0.5, -1.0
    for threshold in values:
        score = f1_score(y, (proba >= threshold).astype(int), zero_division=0)
        if score > best_f1:
            best_t, best_f1 = float(threshold), float(score)
    return best_t


def _fit(X, y, cfg, n_estimators: int | None = None) -> ExtraTreesClassifier:
    train = cfg.recognizer_train
    depth = int(train.max_depth or 0) or None
    model = ExtraTreesClassifier(
        n_estimators=int(n_estimators or train.n_estimators),
        max_depth=depth,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
    )
    model.fit(X, y)
    return model


def _select_threshold(X, y, cfg, log=print) -> float:
    """时间序交叉验证选阈值；每折都只用过去的数据训练。"""
    positives = int(y.sum())
    if positives < 6 or len(y) - positives < 6:
        return 0.5
    folds = min(3, max(2, positives // 5))
    splitter = TimeSeriesSplit(n_splits=folds)
    picked = []
    smaller = max(60, int(cfg.recognizer_train.n_estimators) // 3)
    for fold, (idx_train, idx_val) in enumerate(splitter.split(X), start=1):
        y_train, y_val = y[idx_train], y[idx_val]
        if len(set(y_train.tolist())) < 2 or y_val.sum() == 0:
            continue
        model = _fit(X[idx_train], y_train, cfg, n_estimators=smaller)
        proba = model.predict_proba(X[idx_val])[:, 1]
        threshold = _best_threshold(y_val, proba)
        picked.append(threshold)
        log(f"阈值交叉验证第 {fold} 折：threshold={threshold:.3f}")
    if not picked:
        return 0.5
    return float(np.median(picked))


def _time_split(times: list[datetime], y: np.ndarray, holdout_ratio: float):
    """按确认时段切分：前 80% 训练，最后 20% 留作回放对比。

    只按正例的时间跨度切，而不是按样本条数：负例分布不均时，按条数切可能
    把留出段切到“最后一刀之后”，导致回放对比没有确认刀。
    """
    positives = [t for t, label in zip(times, y) if label]
    if len(positives) < 2:
        return len(times)
    start, end = min(positives), max(positives)
    if end <= start:
        return len(times)
    holdout_start = start + (end - start) * (1.0 - float(holdout_ratio))
    for index, moment in enumerate(times):
        if moment >= holdout_start:
            return index
    return len(times)


def _write_model(cfg, version: str, payload: dict, meta: dict) -> Path:
    model_path, meta_path = registry.version_files(cfg, version)
    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(payload, model_path)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return model_path


def _update_meta(cfg, version: str, **changes) -> dict:
    _, meta_path = registry.version_files(cfg, version)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        meta = {}
    meta.update(changes)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def _minute_frame(cfg, rows: list[dict]) -> pd.DataFrame:
    n = int(cfg.face.n_supports)
    records = []
    for row in rows:
        left = row.get("left") or []
        right = row.get("right") or []
        for index in range(1, n + 1):
            records.append({
                "采集时间": row["minute"],
                "轮次": 0,
                "支架编号": index,
                "左前立柱压力": left[index - 1] if index <= len(left) else None,
                "右前立柱压力": right[index - 1] if index <= len(right) else None,
                "异常": "",
            })
    return pd.DataFrame(records)


def _run_replay(cfg, db, model_path: Path, feed_start: datetime,
                collect_start: datetime, end: datetime, log=print,
                cancel=None) -> list[datetime]:
    from .detector import PressureActivityService

    rec = cfg.recognizer
    assert rec is not None
    minutes = db.list_minutes(cfg.face.id, feed_start.strftime("%Y-%m-%d %H:%M:%S"),
                              end.strftime("%Y-%m-%d %H:%M:%S"), limit=10 ** 9)
    if not minutes:
        return []
    with tempfile.TemporaryDirectory(prefix="recognizer-replay-") as tmp:
        svc = PressureActivityService(
            model_file=model_path,
            state_file=Path(tmp) / "state.json",
            supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
            start_cut=1, base_distance=0.0,
            decision_minutes=int(rec.decision_minutes),
            maintenance_start_hour=int(rec.maintenance_start_hour),
            maintenance_end_hour=int(rec.maintenance_end_hour),
            maintenance_enabled=True,
            pressure_min=float(rec.pressure_min), pressure_max=float(rec.pressure_max),
            fill_value=float(rec.fill_value), threshold=rec.threshold,
            min_gap_bins=rec.min_gap_bins, valid_ratio_min=rec.valid_ratio_min,
        )
        for offset in range(0, len(minutes), 1440):
            _check_cancel(cancel)
            frame = _minute_frame(cfg, minutes[offset:offset + 1440])
            svc.ingest(frame, flush=True)
        events = svc.st.get("events") or []
    out = []
    for event in events:
        try:
            at = datetime.fromisoformat(str(event.get("进刀时间")))
        except (TypeError, ValueError):
            continue
        if collect_start < at <= end:
            out.append(at)
    log(f"回放 {Path(model_path).name}："
        f"{collect_start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M} 识别 {len(out)} 刀")
    return out


def _compare(confirmed: list[datetime], predicted: list[datetime],
             window_minutes: int) -> dict:
    tolerance = timedelta(minutes=2 * int(window_minutes))
    matched_confirmed = set()
    matched_pred = set()
    for ci, cut_time in enumerate(confirmed):
        for pi, event_time in enumerate(predicted):
            if pi in matched_pred:
                continue
            if abs(event_time - cut_time) <= tolerance:
                matched_confirmed.add(ci)
                matched_pred.add(pi)
                break
    tp = len(matched_confirmed)
    missed = len(confirmed) - tp
    extra = len(predicted) - len(matched_pred)
    return {
        "confirmed": len(confirmed), "predicted": len(predicted),
        "matched": tp, "missed": missed, "extra": extra,
        "recall": round(tp / len(confirmed), 4) if confirmed else None,
        "precision": round(tp / len(predicted), 4) if predicted else None,
    }


def _confirmed_times(db, face_id: str, start: datetime, end: datetime) -> list[datetime]:
    state = db.get_numbering(face_id)
    until = (None if state.get("numbering_confirmed")
             else int(state.get("confirmed_until_cut") or 0))
    cuts = db.list_cuts(face_id, to_cut=until, limit=10 ** 9)
    out = []
    for cut in cuts:
        try:
            moment = datetime.fromisoformat(str(cut.get("cut_time")))
        except (TypeError, ValueError):
            continue
        if moment.tzinfo is not None:
            moment = moment.replace(tzinfo=None)
        if start < moment <= end:
            out.append(moment)
    return out


def prune_versions(cfg, db, keep: int | None = None, log=print) -> list[str]:
    """保留最近 keep 个识别模型版本 + 当前启用版本。"""
    limit = int(keep if keep is not None else cfg.recognizer_train.keep_versions)
    versions = registry.list_versions(cfg)
    active = registry.active_version(db, REC_ID)
    keep_names = {item["version"] for item in versions[:max(1, limit)]}
    if active:
        keep_names.add(active)
    gone = []
    for item in versions:
        if item["version"] in keep_names:
            continue
        shutil.rmtree(Path(item["path"]), ignore_errors=True)
        gone.append(item["version"])
    if gone:
        log(f"清理旧识别模型版本：{', '.join(gone)}")
    return gone


def train_recognizer(cfg, db, *, force: bool = False, log=print,
                     cancel=None, progress=None) -> dict:
    """训练一个识别模型候选版本；返回版本、指标和样本统计。"""
    _check_cancel(cancel)
    if progress:
        progress(0.02)
    train_cfg = cfg.recognizer_train
    confirmed = int(db.count_confirmed_cuts(cfg.face.id))
    days = int(db.minute_day_count(cfg.face.id))
    missing = {}
    if confirmed < int(train_cfg.min_cuts):
        missing["cuts"] = int(train_cfg.min_cuts) - confirmed
    if days < int(train_cfg.min_days):
        missing["days"] = int(train_cfg.min_days) - days
    if missing and not force:
        detail = []
        if "cuts" in missing:
            detail.append(f"已确认 {confirmed}/{train_cfg.min_cuts} 刀，还差 {missing['cuts']} 刀")
        if "days" in missing:
            detail.append(f"有效分钟数据 {days}/{train_cfg.min_days} 天，还差 {missing['days']} 天")
        raise WaitingForData("等待更多确认数据：" + "；".join(detail), missing)

    log(f"face={cfg.face.id} 识别模型训练：确认 {confirmed} 刀，分钟数据 {days} 天")
    current_path, current_meta, current_source = registry.resolve_model(cfg, db)
    log(f"回放对比基准：{current_source}（{current_path}）")
    if progress:
        progress(0.1)
    _check_cancel(cancel)

    data = build_dataset(cfg, db)
    log("样本统计：" + "，".join(f"{k}={v}" for k, v in data.stats.items()))
    if data.positives < 2 or data.negatives < 2:
        raise WaitingForData(
            f"可用于训练的窗口不足：正例 {data.positives}、负例 {data.negatives}；"
            "请继续确认刀号并保留分钟数据", {"positives": data.positives,
                                              "negatives": data.negatives})
    _check_cancel(cancel)
    if progress:
        progress(0.2)

    split = _time_split(data.times, data.y, train_cfg.holdout_ratio)
    if split <= 0 or split >= len(data.y):
        split = int(len(data.y) * (1 - float(train_cfg.holdout_ratio)))
    X_train, y_train = data.X[:split], data.y[:split]
    X_hold, y_hold = data.X[split:], data.y[split:]
    if len(set(y_train.tolist())) < 2:
        # 留出段切得太早，退回到按窗口数比例切分。
        split = int(len(data.y) * (1 - float(train_cfg.holdout_ratio)))
        X_train, y_train = data.X[:split], data.y[:split]
        X_hold, y_hold = data.X[split:], data.y[split:]
    log(f"按时间切分：训练 {len(y_train)} 窗（正例 {int(y_train.sum())}），"
        f"留出 {len(y_hold)} 窗（正例 {int(y_hold.sum())}）")

    threshold = _select_threshold(X_train, y_train, cfg, log)
    _check_cancel(cancel)
    log(f"最终阈值：{threshold:.3f}")
    model = _fit(X_train, y_train, cfg)
    if progress:
        progress(0.55)
    _check_cancel(cancel)

    version = db.next_recognizer_version()
    # 工作区可能从别处复制过识别模型目录；跳过早已被占用的编号，避免覆盖。
    while registry.version_dir(cfg, version).exists():
        version = db.next_recognizer_version()
    base_path, base_meta, _ = registry.resolve_model(cfg, db)
    try:
        base = joblib.load(base_path)
    except Exception:
        base = {}
    ratio = float(base.get("valid_ratio_min") or 0.8)
    payload = {
        "classifier": model,
        "feature_names": list(data.feature_names),
        "threshold": float(threshold),
        "min_gap_bins": int(base.get("min_gap_bins") or 8),
        "valid_ratio_min": ratio,
        "event_mode": str(base.get("event_mode") or "decision"),
        "trained_period": (
            f"{data.times[0]:%Y-%m-%d} to {data.times[-1]:%Y-%m-%d}"
            if data.times else ""),
        "algorithm": "ExtraTrees",
    }
    holdout_start = data.times[split] if split < len(data.times) else None
    meta = {
        "recognizer": REC_ID,
        "face": cfg.face.id,
        "n_supports": int(cfg.face.n_supports),
        "decision_minutes": int(cfg.recognizer.decision_minutes),
        "pressure_min": float(cfg.recognizer.pressure_min),
        "pressure_max": float(cfg.recognizer.pressure_max),
        "fill_value": float(cfg.recognizer.fill_value),
        "warmup_bins": int(RECOGNIZER_WARMUP_BINS),
        "bins_window": int(RECOGNIZER_BINS_WINDOW),
        "trained_period": payload["trained_period"],
        "confirmed_range": {
            "from_cut": int(min((c["cut_no"] for c in db.list_cuts(
                cfg.face.id, limit=10 ** 9)), default=0)),
            "to_cut": int(db.max_cut(cfg.face.id)),
            "confirmed_cuts": confirmed,
        },
        "samples": {
            "windows": int(len(data.y)),
            "positives": int(data.y.sum()),
            "negatives": int(len(data.y) - data.y.sum()),
            "holdout": int(len(y_hold)),
            "dataset": data.stats,
        },
        "threshold": float(threshold),
        "status": CANDIDATE,
        "source": current_source,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    model_path = _write_model(cfg, version, payload, meta)
    if progress:
        progress(0.7)
    _check_cancel(cancel)

    replay = {}
    if holdout_start is not None and len(y_hold):
        holdout_end = data.times[-1]
        warm_start = holdout_start - timedelta(
            minutes=int(cfg.recognizer.decision_minutes) * (RECOGNIZER_WARMUP_BINS + 2))
        try:
            confirmed_times = _confirmed_times(db, cfg.face.id, holdout_start, holdout_end)
            for label, path in (("candidate", model_path), ("current", current_path)):
                predicted = _run_replay(cfg, db, path, warm_start, holdout_start,
                                        holdout_end, log, cancel=cancel)
                replay[label] = _compare(confirmed_times, predicted,
                                         int(cfg.recognizer.decision_minutes))
            replay["holdout"] = {
                "from": holdout_start.strftime("%Y-%m-%d %H:%M:%S"),
                "to": holdout_end.strftime("%Y-%m-%d %H:%M:%S"),
                "confirmed": len(confirmed_times),
                "tolerance_windows": 2,
            }
            if confirmed < int(train_cfg.warn_below_cuts):
                replay["note"] = "样本偏少，结论仅供参考"
        except Exception as exc:
            log(f"回放对比失败（模型已保存，可稍后手动评估）：{exc}")
            replay["error"] = str(exc)
    meta = _update_meta(cfg, version, replay=replay)
    if progress:
        progress(0.95)
    _check_cancel(cancel)
    prune_versions(cfg, db, log=log)
    log(f"识别模型候选版本 {version} 已保存（未自动启用）")
    return {"version": version, "status": CANDIDATE, "threshold": threshold,
            "metrics": replay, "samples": meta.get("samples"), "path": str(model_path)}


def activate(cfg, db, version: str) -> dict:
    """启用一个面识别模型版本；文件不完整或无法加载时抛 ValueError。"""
    if not registry.version_complete(cfg, version):
        raise ValueError(f"识别模型版本 {version} 文件不完整")
    model_path, _ = registry.version_files(cfg, version)
    try:
        joblib.load(model_path)
        _validate_contract(cfg, model_path)
    except Exception as exc:
        raise ValueError(f"识别模型版本 {version} 无法加载：{exc}") from exc
    previous = registry.active_version(db, REC_ID)
    if previous and previous != version:
        _update_meta(cfg, previous, status=ARCHIVED)
    _update_meta(cfg, version, status=ACTIVE)
    registry.set_active_version(db, REC_ID, version)
    return {"active": version, "previous": previous}


def _validate_contract(cfg, model_path: Path) -> None:
    """用当前面的预处理口径构造一次识别服务，提前暴露模型契约不匹配。"""
    from .detector import PressureActivityService

    rec = cfg.recognizer
    if rec is None:
        raise ValueError("工作面缺少识别配置")
    with tempfile.TemporaryDirectory(prefix="recognizer-check-") as tmp:
        PressureActivityService(
            model_file=model_path, state_file=Path(tmp) / "state.json",
            supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
            start_cut=int(rec.start_cut), base_distance=float(rec.base_distance_m),
            decision_minutes=int(rec.decision_minutes),
            maintenance_start_hour=int(rec.maintenance_start_hour),
            maintenance_end_hour=int(rec.maintenance_end_hour),
            maintenance_enabled=True,
            pressure_min=float(rec.pressure_min), pressure_max=float(rec.pressure_max),
            fill_value=float(rec.fill_value), threshold=rec.threshold,
            min_gap_bins=rec.min_gap_bins, valid_ratio_min=rec.valid_ratio_min,
        )


def deactivate(cfg, db) -> dict:
    """回退到内置模型。"""
    previous = registry.active_version(db, REC_ID)
    if previous:
        _update_meta(cfg, previous, status=ARCHIVED)
    registry.set_active_version(db, REC_ID, None)
    return {"active": None, "previous": previous}


def status(cfg, db) -> dict:
    """接口用：当前模型、门槛进度和版本列表。"""
    info = registry.describe(cfg, db)
    min_cuts = int(cfg.recognizer_train.min_cuts)
    min_days = int(cfg.recognizer_train.min_days)
    confirmed = int(db.count_confirmed_cuts(cfg.face.id))
    days = int(db.minute_day_count(cfg.face.id))
    versions = []
    for item in registry.list_versions(cfg):
        meta = item["meta"]
        versions.append({
            "version": item["version"],
            "ready": bool(item["ready"]),
            "status": meta.get("status") or CANDIDATE,
            "created_at": meta.get("created_at"),
            "trained_period": meta.get("trained_period"),
            "samples": meta.get("samples") or {},
            "replay": meta.get("replay") or {},
            "active": info.get("version") == item["version"],
        })
    progress = {
        "confirmed_cuts": confirmed,
        "min_cuts": min_cuts,
        "warn_below_cuts": int(cfg.recognizer_train.warn_below_cuts),
        "days": days,
        "min_days": min_days,
        "ready": confirmed >= min_cuts and days >= min_days,
        "missing_cuts": max(0, min_cuts - confirmed),
        "missing_days": max(0, min_days - days),
        "small_sample": confirmed < int(cfg.recognizer_train.warn_below_cuts),
    }
    return {"current": info, "progress": progress, "versions": versions,
            "keep_versions": int(cfg.recognizer_train.keep_versions)}
