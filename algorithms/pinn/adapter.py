"""PINN 平台适配层：cuts → 网格、按面训练、下一刀推理。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.ndimage import median_filter

from algorithms.pinn import main as pinn
from algorithms.pinn.bundle import PinnBundle

VALID_APPROVED = ("approved", "auto_approved")


@dataclass(frozen=True)
class PinnGeometry:
    """PINN 网格几何；首版 history/half_w 固定 8/2，间距和步距按面配置。"""

    history: int = 8
    half_w: int = 2
    support_spacing_m: float = 1.75
    advance_step_m: float = 0.865

    @classmethod
    def from_cfg(cls, cfg) -> "PinnGeometry":
        spacing = cfg.face.support_spacing_m
        if spacing is None:
            raise RuntimeError("PINN 需要工作面支架间距 support_spacing_m")
        return cls(history=int(cfg.pinn.history), half_w=int(cfg.pinn.half_w),
                   support_spacing_m=float(spacing),
                   advance_step_m=float(cfg.face.step_m))

    @classmethod
    def from_bundle(cls, bundle: PinnBundle) -> "PinnGeometry":
        return cls(history=int(bundle.history), half_w=int(bundle.half_w),
                   support_spacing_m=float(bundle.grid_length),
                   advance_step_m=float(bundle.grid_distance))


def geometry_of(bundle: PinnBundle) -> PinnGeometry:
    return PinnGeometry.from_bundle(bundle)


def _cut_rows(cfg, cuts: list[dict], geometry: PinnGeometry, training: bool = False) -> pd.DataFrame:
    n = int(cfg.face.n_supports)
    rows = []
    for c in cuts:
        status = c.get("status")
        if training and status not in VALID_APPROVED:
            continue
        if not training and status == "rejected":
            continue
        vals = c.get("values") or []
        if len(vals) != n:
            continue
        excluded = set(c.get("excluded") or [])
        distance = float(c.get("distance_m") or 0.0)
        for i, v in enumerate(vals):
            p = np.nan
            if (i + 1) not in excluded and v is not None:
                try:
                    p = float(v)
                except (TypeError, ValueError):
                    p = np.nan
            # 原 PINN 清洗口径：p<=0 视为无效
            if not np.isfinite(p) or p <= 0:
                p = np.nan
            rows.append({
                pinn.DISTANCE_COL: distance,
                pinn.LENGTH_COL: (i + 1) * geometry.support_spacing_m,
                pinn.PRESSURE_COL: p,
            })
    return pd.DataFrame(rows)


def cuts_to_grid(cfg, cuts: list[dict], geometry: PinnGeometry | None = None,
                 training: bool = False) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """构建 PINN 的 (推进距离 × 工作面长度) 网格与因果输入场。"""
    geometry = geometry or PinnGeometry.from_cfg(cfg)
    if int(cfg.face.n_supports) < 2 * int(geometry.half_w) + 1:
        raise RuntimeError(f"PINN 需要至少 {2 * int(geometry.half_w) + 1} 个支架，当前 {cfg.face.n_supports}")
    frame = _cut_rows(cfg, cuts, geometry, training=training)
    if frame.empty:
        raise RuntimeError("没有可用的历史刀，无法构造 PINN 网格")
    grid_df = pinn.build_grid(frame, geometry.support_spacing_m, geometry.advance_step_m)
    n = int(cfg.face.n_supports)
    lengths = [(i + 1) * geometry.support_spacing_m for i in range(n)]
    grid_df = grid_df.reindex(columns=lengths)
    grid = grid_df.to_numpy(dtype=float)
    # 个别支架整列无效时用该行中位数补齐，保持 n 列
    row_med = np.nanmedian(grid, axis=1, keepdims=True)
    grid = np.where(np.isfinite(grid), grid, row_med)
    global_med = float(np.nanmedian(grid)) if np.isfinite(grid).any() else 30.0
    grid = np.where(np.isfinite(grid), grid, global_med)
    grid_df = pd.DataFrame(grid, index=grid_df.index, columns=lengths)
    # 因果输入：只在同一推进断面内沿工作面长度做中值滤波（不使用未来行）
    input_field = median_filter(grid, size=(1, 3), mode="nearest")
    input_field = np.clip(input_field, 1e-6, None)
    return grid_df, grid, input_field


def build_ctx(cfg, db, cuts: list[dict], training: bool = True,
              geometry: PinnGeometry | None = None) -> dict:
    geometry = geometry or PinnGeometry.from_cfg(cfg)
    grid_df, grid, input_field = cuts_to_grid(cfg, cuts, geometry=geometry, training=training)
    X, y, rids, cids = pinn.build_samples(input_field, grid,
                                          history=geometry.history, half_w=geometry.half_w)
    xy = pinn.coords(rids, cids, *grid.shape)
    return {
        "n": len(cuts), "cuts": cuts, "grid_df": grid_df, "grid": grid,
        "input_field": input_field, "X": X, "y": y, "rids": rids, "cids": cids, "xy": xy,
        "geometry": geometry,
    }


def make_models(bundle: PinnBundle):
    """按版本包里的 state_dict 构造集成网络。"""
    models = []
    for member in bundle.members:
        m = pinn.ModifiedMLP(
            int(member.get("input_dim") or bundle.sx.n_features_in_),
            hidden=int(member.get("hidden") or 512),
            depth=int(member.get("depth") or 6),
            ff_dim=32, ff_scale=2.0, skip_recent=True, half_w=int(bundle.half_w),
        )
        m.load_state_dict(member["sd"])
        m.eval()
        models.append(m)
    return models


def predict_bundle(bundle: PinnBundle, X: np.ndarray, xy: np.ndarray,
                   models=None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回 (mu, lo, hi)，单位 MPa。"""
    models = models or make_models(bundle)
    mus = []
    for m in models:
        mu, _ = pinn.predict(m, X, xy, bundle.sx, bundle.sy)
        mus.append(mu)
    mu = np.mean(mus, axis=0)
    return mu, mu - bundle.q, mu + bundle.q


def evaluate_on(cfg, bundle: PinnBundle, ctx: dict, first: int):
    """验证窗口内的 (实测, 预测, 沿用上一刀基线)。"""
    rids, cids = ctx["rids"], ctx["cids"]
    mask = rids >= int(first)
    if not mask.any():
        return np.array([]), np.array([]), np.array([])
    y = ctx["y"][mask]
    X = ctx["X"][mask]
    xy = ctx["xy"][mask]
    pred, _, _ = predict_bundle(bundle, X, xy)
    grid = ctx["grid"]
    prev = np.array([grid[r - 1, c] for r, c in zip(rids[mask], cids[mask])], dtype=float)
    ok = np.isfinite(y) & np.isfinite(pred)
    return y[ok], pred[ok], prev[ok]


def _next_samples(input_field: np.ndarray, row: int, cols: int,
                  geometry: PinnGeometry):
    """只为目标行 row 构造 history×half_w 窗口 + 9 工程特征。"""
    H, half = int(geometry.history), int(geometry.half_w)
    X, cids = [], []
    for c in range(half, cols - half):
        block = input_field[row - H:row, c - half:c + half + 1][::-1]
        recent = block[:, half]
        spatial = block[0]
        diffs = recent[:-1] - recent[1:]
        eng = np.array([
            recent[0] - recent[1],
            recent[0] - 2 * recent[1] + recent[2],
            recent.mean(), recent.std(), recent.max(),
            spatial.mean(), spatial.std(),
            c / (cols - 1),
            diffs.max(),
        ])
        X.append(np.r_[block.ravel(), eng])
        cids.append(c)
    return np.asarray(X, dtype=np.float32), np.asarray(cids)


def predict_for_cut(cfg, db, bundle: PinnBundle, base_cut: int, models=None):
    """预测第 base_cut+1 刀 n_supports 个支架；返回 (values, lo, hi)。"""
    geometry = geometry_of(bundle)
    cuts = [c for c in db.list_cuts(cfg.face.id, to_cut=int(base_cut), limit=10 ** 6)
            if c["status"] != "rejected"]
    if len(cuts) < geometry.history + 1:
        raise RuntimeError(f"PINN 历史不足：需要至少 {geometry.history + 1} 刀")
    _, grid, input_field = cuts_to_grid(cfg, cuts, geometry=geometry, training=False)
    rows, cols = grid.shape
    X, cids = _next_samples(input_field, rows, cols, geometry)
    xy = pinn.coords(np.full(len(cids), rows), cids, rows + 1, cols)
    mu, lo, hi = predict_bundle(bundle, X, xy, models=models)
    n = int(cfg.face.n_supports)
    values = _fill_columns(mu, cids, n, geometry.half_w)
    lower = _fill_columns(lo, cids, n, geometry.half_w)
    upper = _fill_columns(hi, cids, n, geometry.half_w)
    values = np.clip(values, 0.0, None)
    lower = np.clip(lower, 0.0, None)
    upper = np.clip(upper, lower, None)
    return values, lower, upper


def _fill_columns(values: np.ndarray, cids: np.ndarray, n: int, half_w: int) -> np.ndarray:
    """把 build_samples 的中间列预测补齐到全部 n 个支架（边缘用最近列）。"""
    out = np.full(n, np.nan, dtype=float)
    cc = np.asarray(cids, dtype=int)
    out[cc] = values
    half = int(half_w)
    if half > 0:
        out[:half] = out[half]
        out[-half:] = out[-half - 1]
    return out


def predict_horizons(cfg, db, bundle: PinnBundle, base_cut: int, horizon: int, models=None):
    """递推预测未来 horizon 刀，返回 (horizon, n_supports)。"""
    if horizon < 1:
        raise ValueError("horizon 必须 >= 1")
    geometry = geometry_of(bundle)
    cuts = [c for c in db.list_cuts(cfg.face.id, to_cut=int(base_cut), limit=10 ** 6)
            if c["status"] != "rejected"]
    if len(cuts) < geometry.history + 1:
        raise RuntimeError(f"PINN 历史不足：需要至少 {geometry.history + 1} 刀")
    _, grid, _ = cuts_to_grid(cfg, cuts, geometry=geometry, training=False)
    models = models or make_models(bundle)
    n = int(cfg.face.n_supports)
    out = []
    for _ in range(int(horizon)):
        input_field = np.clip(median_filter(grid, size=(1, 3), mode="nearest"), 1e-6, None)
        rows, cols = grid.shape
        X, cids = _next_samples(input_field, rows, cols, geometry)
        xy = pinn.coords(np.full(len(cids), rows), cids, rows + 1, cols)
        mu, _, _ = predict_bundle(bundle, X, xy, models=models)
        values = np.clip(_fill_columns(mu, cids, n, geometry.half_w), 0.0, None)
        out.append(values)
        grid = np.vstack([grid, values])
    return np.asarray(out, dtype=float)


def _bundle_from_train(cfg, members_out, sx, sy, q, info) -> PinnBundle:
    extra = {k: info[k] for k in
             ("train_seconds", "epochs", "patience", "n_pde", "pde_every",
              "batch", "lr", "lbfgs_outer", "no_lbfgs", "warm_start", "mode")
             if k in info}
    return PinnBundle(
        members=members_out, sx=sx, sy=sy, q=float(q),
        n_supports=int(cfg.face.n_supports),
        history=int(info.get("history") or cfg.pinn.history),
        half_w=int(info.get("half_w") or cfg.pinn.half_w),
        train_rows=int(info.get("train_rows") or 0),
        grid_distance=float(info.get("grid_distance") or cfg.face.step_m),
        grid_length=float(info.get("grid_length") or cfg.face.support_spacing_m),
        source="face", extra=extra,
    )


def train_face(cfg, ctx: dict, first: int, mode: str, base=None, log=print):
    """在当前面网格上训练 PINN 集成；first 为验证窗口起点。

    ``mode="finetune"`` 且传入 ``base`` 时从冠军权重热启动，只跑
    ``pinn_finetune_epochs`` 轮并跳过大部分 L-BFGS，避免与 full 等价。
    """
    geometry: PinnGeometry = ctx.get("geometry") or PinnGeometry.from_cfg(cfg)
    grid = np.asarray(ctx["grid"], dtype=float)
    target = np.asarray(ctx["grid"], dtype=float)
    # 只用 first 之前的刀训练，避免验证窗口泄漏；至少保留 history+3 行
    limit = max(int(geometry.history) + 3, int(first))
    grid = grid[:limit]
    target = target[:limit]
    if grid.shape[0] < int(geometry.history) + 3:
        raise RuntimeError(f"PINN 历史不足：需要至少 {geometry.history + 3} 刀，当前 {grid.shape[0]}")
    warm = str(mode) == "finetune" and base is not None
    epochs = (int(getattr(cfg.pinn, "finetune_epochs", 8)) if warm
              else int(cfg.pinn.epochs))
    lbfgs_outer = 2 if warm else int(getattr(cfg.pinn, "lbfgs_outer", 5))
    progress = ctx.get("progress")
    members, sx, sy, q, metrics, info = pinn.train_from_grid(
        grid, target, geometry, members=int(cfg.pinn.members), epochs=epochs,
        device=str(cfg.pinn.device), log=log, progress=progress,
        cancel=ctx.get("cancel"),
        patience=int(getattr(cfg.pinn, "patience", 20)),
        n_pde=int(getattr(cfg.pinn, "n_pde", 128)),
        pde_every=int(getattr(cfg.pinn, "pde_every", 2)),
        batch=int(getattr(cfg.pinn, "batch", 1024)),
        lr=float(getattr(cfg.pinn, "lr", 8e-4)),
        lbfgs_outer=lbfgs_outer,
        base_members=base.members if warm else None,
        scalers=(base.sx, base.sy) if warm else None,
    )
    info["mode"] = "finetune" if warm else "full"
    info["metrics"] = info.get("metrics") or {}
    return _bundle_from_train(cfg, members, sx, sy, q, info)


def refit_face(cfg, model: PinnBundle, ctx: dict, log=print):
    """训练通过后的补训。

    默认 ``cfg.pinn.refit="none"``：直接沿用训练阶段 best checkpoint，避免把
    训练成本翻倍；``"light"`` 时在全部数据上从当前权重再补几轮（不跑 L-BFGS）。
    """
    policy = str(getattr(cfg.pinn, "refit", "none") or "none").strip().lower()
    if policy != "light":
        log("PINN refit=none：沿用训练阶段权重，不重复训练")
        return model
    geometry: PinnGeometry = ctx.get("geometry") or geometry_of(model)
    grid = np.asarray(ctx["grid"], dtype=float)
    epochs = max(1, int(getattr(cfg.pinn, "refit_epochs", 3)))
    log(f"PINN refit=light：全部数据补训 {epochs} 轮")
    members, sx, sy, q, metrics, info = pinn.train_from_grid(
        grid, grid, geometry, members=len(model.members), epochs=epochs,
        device=str(cfg.pinn.device), log=log, cancel=ctx.get("cancel"),
        patience=epochs, n_pde=int(getattr(cfg.pinn, "n_pde", 128)),
        pde_every=int(getattr(cfg.pinn, "pde_every", 2)),
        batch=int(getattr(cfg.pinn, "batch", 1024)),
        lr=float(getattr(cfg.pinn, "lr", 8e-4)),
        lbfgs_outer=1, no_lbfgs=True,
        base_members=model.members, scalers=(model.sx, model.sy),
    )
    info["mode"] = "refit_light"
    return _bundle_from_train(cfg, members, sx, sy, q, info)


def import_pretrained(cfg, db, models_dir: Path, version: str, log=print):
    """把交付包里的 40109 预训练成员导入为一个平台版本（仅迁移用途）。"""
    geometry = PinnGeometry.from_cfg(cfg)
    if int(cfg.face.n_supports) != 172 or abs(geometry.support_spacing_m - 1.75) > 0.02 \
            or abs(geometry.advance_step_m - 0.865) > 0.05:
        raise RuntimeError("旧 40109 PINN 权重仅用于 172 架/1.75 m/0.865 m 迁移，请使用按面训练")
    cuts = [c for c in db.all_cuts(cfg.face.id) if c["status"] in VALID_APPROVED]
    if len(cuts) < int(cfg.pinn.min_cuts):
        raise RuntimeError(f"PINN 预训练导入需要至少 {cfg.pinn.min_cuts} 刀审核通过数据，当前 {len(cuts)}")
    grid_df, grid, input_field = cuts_to_grid(cfg, cuts, geometry=geometry, training=True)
    X, y, rids, cids = pinn.build_samples(input_field, grid,
                                          history=geometry.history, half_w=geometry.half_w)
    train_mask = rids < int(grid.shape[0] * 0.60)
    if not train_mask.any():
        raise RuntimeError("PINN 无法划分训练集")
    from sklearn.preprocessing import StandardScaler
    sx, sy = StandardScaler(), StandardScaler()
    sx.fit(X[train_mask])
    sy.fit(y[train_mask].reshape(-1, 1))

    members = []
    cache = pinn.CACHE
    for k in range(3):
        p = cache / f"ens_member_rawtarget_{k}.pt"
        if not p.exists():
            raise FileNotFoundError(f"缺少 PINN 预训练权重：{p}")
        ck = pinn.torch.load(p, map_location="cpu", weights_only=False)
        members.append({
            "sd": ck["sd"], "hidden": int(ck.get("hidden", 512)),
            "depth": int(ck.get("depth", 6)), "D": float(ck.get("D", 0.5)),
            "seed": ck.get("seed"), "input_dim": int(X.shape[1]),
        })
    q = 5.289386749267578
    npz = cache / "ens_eval_rawtarget.npz"
    if npz.exists():
        z = np.load(npz, allow_pickle=True)
        q = float(z["q_aci80"]) if "q_aci80" in z else q
    bundle = PinnBundle(members=members, sx=sx, sy=sy, q=q, n_supports=int(cfg.face.n_supports),
                        history=geometry.history, half_w=geometry.half_w,
                        train_rows=int(grid.shape[0]),
                        grid_distance=geometry.advance_step_m,
                        grid_length=geometry.support_spacing_m,
                        source="pretrained", extra={"train_rows_source": int(grid.shape[0])})
    # 版本指标：在最后 20% 的已通过刀上评估
    test_mask = rids >= int(grid.shape[0] * 0.80)
    metrics = {}
    if test_mask.any():
        mu, _, _ = predict_bundle(bundle, X[test_mask],
                                  pinn.coords(rids[test_mask], cids[test_mask], *grid.shape))
        m = pinn.metrics_pack(y[test_mask], mu)
        metrics = {"holdout_mae": m["MAE (MPa)"], "holdout_rmse": m["RMSE (MPa)"],
                   "holdout_p10": m["相对误差<10%"], "holdout_p20": m["相对误差<20%"]}
    info = {
        "mode": "full", "train_from_cut": int(cuts[0]["cut_no"]),
        "train_to_cut": int(cuts[-1]["cut_no"]),
        "includes_sim": any(c.get("source") == "sim" for c in cuts),
        "metrics": metrics, "created_at": pinn.time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "交付包预训练权重 + 当前历史拟合 scaler",
        "face_id": cfg.face.id, "n_supports": int(cfg.face.n_supports),
        "support_spacing_m": geometry.support_spacing_m,
        "advance_step_m": geometry.advance_step_m,
        "feature_version": 1,
    }
    from algorithms.pinn.bundle import save as save_bundle
    save_bundle(bundle, models_dir, version, info)
    log(f"PINN 预训练版本 {version} 已导入（{len(members)} 成员，MAE {metrics.get('holdout_mae', float('nan')):.3f}）")
    return bundle, info
