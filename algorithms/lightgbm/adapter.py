"""LightGBM 平台适配层：从本地库 cuts 构建长表特征、训练/评估、预测下一刀。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from algorithms.lightgbm import main as lgb_main
from algorithms.lightgbm.bundle import LightGbmBundle
from yyzj.core.cancel import Cancelled


def _params(cfg) -> dict:
    spacing = cfg.face.support_spacing_m
    lg = cfg.lightgbm
    return {
        "spacing": float(spacing) if spacing is not None else None,
        "valid_min": float(lg.valid_min),
        "lag_steps": int(lg.lag_steps),
        "roll_windows": [int(w) for w in (lg.roll_windows or [])],
    }


def cuts_to_frame(cfg, cuts: list[dict], training: bool = False, *,
                  spacing: float | None = None, valid_min: float | None = None) -> pd.DataFrame:
    """把本地库 cuts 展开成算法要求的 (advance_distance, working_face_length, pressure) 长表。"""
    p = _params(cfg)
    spacing = float(spacing) if spacing is not None else p["spacing"]
    valid_min = float(valid_min if valid_min is not None else p["valid_min"])
    if spacing is None:
        raise RuntimeError("LightGBM 需要工作面支架间距 support_spacing_m（或使用模型包内间距）")
    n = int(cfg.face.n_supports)
    rows = []
    for c in cuts:
        status = c.get("status")
        if training and status not in ("approved", "auto_approved"):
            continue
        if not training and status == "rejected":
            continue
        vals = c.get("values") or []
        if len(vals) != n:
            continue
        excluded = set(c.get("excluded") or [])
        distance = float(c.get("distance_m") or 0.0)
        cut_no = int(c["cut_no"])
        for i, v in enumerate(vals):
            pv = np.nan
            if (i + 1) not in excluded and v is not None:
                try:
                    pv = float(v)
                except (TypeError, ValueError):
                    pv = np.nan
            valid = bool(np.isfinite(pv) and pv >= valid_min)
            rows.append({
                "advance_distance": distance,
                "working_face_length": (i + 1) * spacing,
                "pressure": pv,
                "is_valid": int(valid),
                "pressure_masked": pv if valid else np.nan,
                "__cut_no__": cut_no,
            })
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    return frame.sort_values(["advance_distance", "working_face_length"]).reset_index(drop=True)


def build_dataset(cfg, cuts: list[dict], training: bool = False, *,
                  spacing: float | None = None, valid_min: float | None = None,
                  lag_steps: int | None = None,
                  roll_windows: list[int] | None = None) -> tuple[pd.DataFrame, list[str]]:
    """构造特征表；返回 (data, feature_cols)。"""
    p = _params(cfg)
    spacing = float(spacing) if spacing is not None else p["spacing"]
    valid_min = float(valid_min if valid_min is not None else p["valid_min"])
    lag_steps = int(lag_steps if lag_steps is not None else p["lag_steps"])
    roll_windows = list(roll_windows if roll_windows is not None else p["roll_windows"])
    if spacing is None:
        raise RuntimeError("LightGBM 需要工作面支架间距 support_spacing_m（或使用模型包内间距）")
    frame = cuts_to_frame(cfg, cuts, training=training, spacing=spacing, valid_min=valid_min)
    if frame.empty:
        raise RuntimeError("没有可用的历史刀，无法构造 LightGBM 特征")
    base = lgb_main.build_temporal_features(frame, "pressure_masked", lag_steps, roll_windows)
    spatial = lgb_main.build_spatial_features(frame, "pressure_masked")
    data = base.merge(
        spatial,
        left_on=["__advance__", "__face__"],
        right_on=["advance_distance", "working_face_length"],
        how="left",
    )
    # 时间特征表丢掉了刀号；按推进距离从原始长表映射回来
    mapping = frame.drop_duplicates("advance_distance").set_index("advance_distance")["__cut_no__"]
    data["__cut_no__"] = data["__advance__"].map(mapping)
    feature_cols = [c for c in base.columns if not c.startswith("__")]
    feature_cols += [c for c in spatial.columns if c.startswith("sp_")]
    return data, feature_cols


def _xy(data: pd.DataFrame, feature_cols: list[str]) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    X = data[feature_cols].astype(float)
    y = data["__target__"].to_numpy(dtype=float)
    persistence = data["lag_0"].to_numpy(dtype=float)
    return X, y, persistence


def _retrain_on_all(model, X, y):
    """用 provisional 模型选出的 best_iteration 在全部数据上重训。"""
    best = int(getattr(model, "best_iteration_", 0) or model.n_estimators)
    params = model.get_params()
    params["n_estimators"] = best
    final = type(model)(**params)
    final.fit(X, y)
    return final


def train_bundle(cfg, data: pd.DataFrame, feature_cols: list[str], cutoff: float,
                 log=print, refit: bool = False, *, spacing: float | None = None,
                 valid_min: float | None = None, lag_steps: int | None = None,
                 roll_windows: list[int] | None = None, cancel=None) -> LightGbmBundle:
    p = _params(cfg)
    spacing = float(spacing) if spacing is not None else p["spacing"]
    valid_min = float(valid_min if valid_min is not None else p["valid_min"])
    lag_steps = int(lag_steps if lag_steps is not None else p["lag_steps"])
    roll_windows = list(roll_windows if roll_windows is not None else p["roll_windows"])
    if spacing is None:
        raise RuntimeError("LightGBM 需要工作面支架间距 support_spacing_m")
    if cancel is not None and cancel():
        raise Cancelled("LightGBM 训练已取消")
    target = data[data["__target__"].notna()].copy()
    if len(target) < 100:
        raise RuntimeError(f"LightGBM 训练样本不足：{len(target)}")
    tr = target[target["__cut_no__"] <= cutoff]
    va = target[target["__cut_no__"] > cutoff]
    if len(va) < 50:
        # bootstrap 或验证窗口过窄：按时间最后 15% 作为校准/早停集
        n_va = max(50, int(len(target) * 0.15))
        tr, va = target.iloc[:-n_va], target.iloc[-n_va:]
    if len(tr) < 50:
        raise RuntimeError(f"LightGBM 训练样本不足：{len(tr)}")
    Xtr, ytr, _ = _xy(tr, feature_cols)
    Xva, yva, _ = _xy(va, feature_cols)
    log(f"LightGBM 训练 {len(tr)} 行，校准/早停 {len(va)} 行，特征 {len(feature_cols)} 维")
    point = lgb_main.train_point(Xtr, ytr, Xva, yva)
    if cancel is not None and cancel():
        raise Cancelled("LightGBM 训练已取消")
    low = lgb_main.train_quantile(Xtr, ytr, Xva, yva, lgb_main.Q_LOW)
    if cancel is not None and cancel():
        raise Cancelled("LightGBM 训练已取消")
    high = lgb_main.train_quantile(Xtr, ytr, Xva, yva, lgb_main.Q_HIGH)
    q = lgb_main.conformal_Q(low, high, Xva, yva)
    if refit:
        # 最终版本用全部审核通过数据重训；q 保留上面的校准结果
        Xall, yall, _ = _xy(target, feature_cols)
        point = _retrain_on_all(point, Xall, yall)
        low = _retrain_on_all(low, Xall, yall)
        high = _retrain_on_all(high, Xall, yall)
    return LightGbmBundle(point=point, low=low, high=high, q=float(q),
                          feature_cols=list(feature_cols),
                          support_spacing=spacing, valid_min=valid_min,
                          lag_steps=lag_steps, roll_windows=roll_windows)


def build_ctx(cfg, db, cuts: list[dict]) -> dict:
    p = _params(cfg)
    data, feature_cols = build_dataset(cfg, cuts, training=True, **p)
    return {"n": len(cuts), "cuts": cuts, "data": data, "feature_cols": feature_cols, "params": p}


def train_model(cfg, ctx: dict, first: int, mode: str, base=None, log=print) -> LightGbmBundle:
    cuts = ctx["cuts"]
    cutoff = float(cuts[max(0, first - 1)]["cut_no"]) if cuts else 0.0
    return train_bundle(cfg, ctx["data"], ctx["feature_cols"], cutoff, log=log,
                        **(ctx.get("params") or {}), cancel=ctx.get("cancel"))


def refit_model(cfg, model: LightGbmBundle, ctx: dict, log=print) -> LightGbmBundle:
    return train_bundle(cfg, ctx["data"], ctx["feature_cols"], float("inf"), log=log, refit=True,
                        **(ctx.get("params") or {}), cancel=ctx.get("cancel"))


def evaluate_on(cfg, model: LightGbmBundle, ctx: dict, first: int):
    """验证窗口内的 (实测, 预测, 沿用上一刀基线)。"""
    cuts = ctx["cuts"]
    data = ctx["data"]
    start_cut = int(cuts[first]["cut_no"]) if first < len(cuts) else 0
    val = data[(data["__cut_no__"] >= start_cut) & data["__target__"].notna()]
    X, y, persistence = _xy(val, model.feature_cols)
    pred = np.asarray(model.point.predict(X), dtype=float)
    ok = np.isfinite(y) & np.isfinite(pred)
    return y[ok], pred[ok], persistence[ok]


def predict_for_cut(cfg, db, model: LightGbmBundle, base_cut: int):
    """预测第 base_cut+1 刀 n_supports 个支架；返回 (values, lo, hi)。"""
    cuts = db.list_cuts(cfg.face.id, to_cut=int(base_cut), limit=10 ** 6)
    if len(cuts) < model.lag_steps + 2:
        raise RuntimeError(f"LightGBM 历史不足：需要至少 {model.lag_steps + 2} 刀")
    data, feature_cols = build_dataset(
        cfg, cuts, training=False, spacing=model.support_spacing, valid_min=model.valid_min,
        lag_steps=model.lag_steps, roll_windows=model.roll_windows)
    last_adv = float(cuts[-1]["distance_m"] or 0.0)
    last = data[data["__advance__"] == last_adv].sort_values("__face__")
    if last.empty:
        raise RuntimeError(f"无法构造第 {base_cut} 刀之后的 LightGBM 特征")
    last = last.reindex(columns=feature_cols + ["__face__"], fill_value=np.nan)
    X = last[feature_cols].astype(float)
    values = np.asarray(model.point.predict(X), dtype=float)
    low = np.asarray(model.low.predict(X), dtype=float) - model.q
    high = np.asarray(model.high.predict(X), dtype=float) + model.q
    values = np.clip(values, 0.0, None)
    low = np.clip(low, 0.0, None)
    high = np.clip(high, low, None)
    n = int(cfg.face.n_supports)
    if len(values) != n:
        raise RuntimeError(f"LightGBM 返回 {len(values)} 个支架，与配置 {n} 不一致")
    return values, low, high


def _matrix(cfg, cuts: list[dict], valid_min: float) -> tuple[np.ndarray, np.ndarray]:
    """窗口内每刀 × 支架的清洗后压力矩阵与推进距离。"""
    n = int(cfg.face.n_supports)
    P = np.full((len(cuts), n), np.nan)
    Adv = np.zeros(len(cuts), dtype=float)
    for i, c in enumerate(cuts):
        Adv[i] = float(c.get("distance_m") or 0.0)
        vals = c.get("values") or []
        if len(vals) != n or c.get("status") == "rejected":
            continue
        row = np.array([np.nan if v is None else float(v) for v in vals], dtype=float)
        for s in c.get("excluded") or []:
            if 1 <= s <= n:
                row[s - 1] = np.nan
        row[~np.isfinite(row) | (row < valid_min)] = np.nan
        P[i] = row
    return P, Adv


def _last_row_features(cfg, cuts: list[dict], feature_cols: list[str], *,
                       valid_min: float, lag_steps: int,
                       roll_windows: list[int]) -> pd.DataFrame:
    """只计算窗口最后一行的特征，供多步递推使用（与 build_dataset 同口径）。"""
    P, Adv = _matrix(cfg, cuts, valid_min)
    T, n = P.shape
    p = P[-1]
    feats: dict[str, np.ndarray] = {}
    feats["lag_0"] = p
    for i in range(1, int(lag_steps) + 1):
        feats[f"lag_{i}"] = P[-1 - i] if T > i else np.full(n, np.nan)
    d1 = P[-2] - P[-3] if T >= 3 else np.full(n, np.nan)
    d2 = (P[-3] - 2 * P[-4] + P[-5]) if T >= 5 else np.full(n, np.nan)
    feats["diff_1_lag"] = d1
    feats["diff_2_lag"] = d2
    for w in roll_windows:
        block = P[max(0, T - 1 - w):T - 1]
        if len(block):
            with np.errstate(all="ignore"):
                feats[f"roll_mean_{w}"] = np.nanmean(block, axis=0)
                feats[f"roll_std_{w}"] = np.nanstd(block, axis=0, ddof=1)
                feats[f"roll_min_{w}"] = np.nanmin(block, axis=0)
                feats[f"roll_max_{w}"] = np.nanmax(block, axis=0)
        else:
            for name in ("mean", "std", "min", "max"):
                feats[f"roll_{name}_{w}"] = np.full(n, np.nan)
    feats["advance_diff"] = np.full(n, Adv[-1] - Adv[-2] if T >= 2 else np.nan)
    shifted = {}
    for k in (1, 2, 5):
        left = np.full(n, np.nan)
        right = np.full(n, np.nan)
        if k < n:
            left[k:] = p[:-k]
            right[:-k] = p[k:]
        shifted[f"left{k}"] = left
        shifted[f"right{k}"] = right
    feats["sp_left1"], feats["sp_right1"] = shifted["left1"], shifted["right1"]
    feats["sp_left2"], feats["sp_right2"] = shifted["left2"], shifted["right2"]
    feats["sp_left5"], feats["sp_right5"] = shifted["left5"], shifted["right5"]
    with np.errstate(all="ignore"):
        feats["sp_mean1"] = np.nanmean(np.stack([shifted["left1"], shifted["right1"]]), axis=0)
        feats["sp_mean5"] = np.nanmean(np.stack([shifted["left5"], shifted["right5"]]), axis=0)
        feats["sp_diff1"] = shifted["right1"] - shifted["left1"]
        feats["sp_diff2"] = shifted["right2"] - shifted["left2"]
        feats["sp_std5"] = np.nanstd(np.stack([shifted["left5"], shifted["right5"]]), axis=0)
    return pd.DataFrame({name: feats[name] for name in feature_cols})[feature_cols].astype(float)


def predict_horizons(cfg, db, model: LightGbmBundle, base_cut: int, horizon: int):
    """递推预测未来 horizon 刀，返回 (horizon, n_supports)。

    特征只依赖最近 50 刀，因此保留滚动窗口；每步把预测值当作下一刀实测值追加，
    用 `_last_row_features` 只重算最后一行特征后再预测下一刀。
    """
    if horizon < 1:
        raise ValueError("horizon 必须 >= 1")
    cuts = db.list_cuts(cfg.face.id, to_cut=int(base_cut), limit=10 ** 6)
    window = max(model.lag_steps, max(model.roll_windows or [0])) + 2
    if len(cuts) < window:
        raise RuntimeError(f"LightGBM 历史不足：需要至少 {window} 刀")
    work = [dict(c) for c in cuts[-window:]]
    _, feature_cols = build_dataset(
        cfg, work, training=False, spacing=model.support_spacing, valid_min=model.valid_min,
        lag_steps=model.lag_steps, roll_windows=model.roll_windows)
    n = int(cfg.face.n_supports)
    out = []
    for _ in range(int(horizon)):
        X = _last_row_features(cfg, work, feature_cols, valid_min=model.valid_min,
                               lag_steps=model.lag_steps,
                               roll_windows=list(model.roll_windows or [5, 10, 20, 50]))
        values = np.clip(np.asarray(model.point.predict(X), dtype=float), 0.0, None)
        out.append(values)
        next_cut = int(work[-1]["cut_no"]) + 1
        next_dist = float(work[-1]["distance_m"] or 0.0) + float(cfg.face.step_m)
        work.append({"cut_no": next_cut, "distance_m": next_dist, "cut_time": None,
                     "values": values.tolist(), "status": "auto_approved",
                     "excluded": [], "source": "pred"})
        work = work[-window:]
    return np.asarray(out, dtype=float)
