"""PINN 训练提速：离线数据源、参数透传、finetune 热启动与 refit 策略。"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from algorithms.pinn import adapter
from algorithms.pinn import main as pinn
from algorithms.pinn.bundle import PinnBundle
from yyzj.config import PinnCfg


def _geometry(history=3, half_w=1):
    return adapter.PinnGeometry(history=history, half_w=half_w,
                                support_spacing_m=1.75, advance_step_m=0.865)


def _cfg(**pinn_overrides):
    pinn_cfg = SimpleNamespace(
        history=3, half_w=1, members=1, epochs=50, finetune_epochs=8,
        patience=20, n_pde=128, pde_every=2, batch=1024, lr=8e-4,
        lbfgs_outer=5, refit="none", refit_epochs=3,
        device="cpu", min_cuts=10, migrate_pretrained=False,
    )
    for key, value in pinn_overrides.items():
        setattr(pinn_cfg, key, value)
    face = SimpleNamespace(id="a", n_supports=5, step_m=0.865, support_spacing_m=1.75)
    return SimpleNamespace(pinn=pinn_cfg, face=face)


def _ctx(rows=12, cols=5):
    grid = np.linspace(30.0, 40.0, rows * cols).reshape(rows, cols)
    return {"grid": grid, "geometry": _geometry()}


def _fake_train(calls):
    def fake(grid, target, geometry, **kwargs):
        calls.append({"grid": grid, "kwargs": kwargs})
        info = {
            "history": int(geometry.history), "half_w": int(geometry.half_w),
            "train_rows": int(grid.shape[0]),
            "grid_distance": float(geometry.advance_step_m),
            "grid_length": float(geometry.support_spacing_m),
            "train_seconds": 1.5, "epochs": kwargs["epochs"],
            "patience": kwargs["patience"], "n_pde": kwargs["n_pde"],
            "lbfgs_outer": kwargs["lbfgs_outer"],
            "no_lbfgs": bool(kwargs.get("no_lbfgs", False)),
            "warm_start": bool(kwargs.get("base_members")),
        }
        members = [{"sd": {}, "hidden": 8, "depth": 2, "D": 0.4,
                    "seed": 1, "input_dim": 14}]
        return members, "SX", "SY", 1.2, {}, info
    return fake


def test_pinn_cfg_defaults():
    cfg = PinnCfg()
    assert cfg.patience == 20
    assert cfg.finetune_epochs == 8
    assert cfg.n_pde == 128
    assert cfg.pde_every == 2
    assert cfg.batch == 1024
    assert cfg.lr == pytest.approx(8e-4)
    assert cfg.lbfgs_outer == 5
    assert cfg.refit == "none"
    assert cfg.refit_epochs == 3


def test_offline_load_and_preprocess_from_wide_xlsx(tmp_path, monkeypatch):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(pinn, "CACHE", cache_dir)
    path = tmp_path / "wide.xlsx"
    rows = []
    for cut in range(1, 7):
        pressure = [30.0 + cut, 31.0 + cut, 32.0 + cut]
        if cut == 3:
            pressure[1] = -1.0  # 未初撑/无效读数应被剔除
        rows.append([cut, 0.865 * cut, f"2026-11-{cut:02d} 08:00:00", *pressure])
    header = ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#", "3#"]
    pd.DataFrame([header] + rows).to_excel(path, index=False, header=False)

    data, n0, n1, spacing, step = pinn.load_and_clean(path)
    assert (n0, n1) == (18, 17)
    assert spacing == pytest.approx(1.75)
    assert step == pytest.approx(0.865)
    assert {pinn.PRESSURE_COL, pinn.DISTANCE_COL, pinn.LENGTH_COL} <= set(data.columns)

    grid_df, grid, target, stats = pinn.preprocess("raw", "causal", data=path)
    assert grid_df.shape == (6, 3)
    assert grid.shape == target.shape == (6, 3)
    assert stats["grid_length"] == pytest.approx(1.75)
    assert stats["grid_distance"] == pytest.approx(0.865)

    _, _, _, spacing2, step2 = pinn.load_and_clean(path, spacing=2.0, step=0.9)
    assert spacing2 == pytest.approx(2.0)
    assert step2 == pytest.approx(0.9)


def test_offline_load_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="--data"):
        pinn.load_and_clean(tmp_path / "missing.xlsx")


def test_finetune_uses_base_weights_and_fewer_epochs(monkeypatch):
    calls = []
    monkeypatch.setattr(pinn, "train_from_grid", _fake_train(calls))
    cfg = _cfg(finetune_epochs=6, lbfgs_outer=5)
    base = PinnBundle(members=[{"sd": {"w": 1}}], sx="BSX", sy="BSY", q=0.5,
                      n_supports=5, history=3, half_w=1, train_rows=20,
                      grid_distance=0.865, grid_length=1.75, source="face")

    bundle = adapter.train_face(cfg, _ctx(), first=10, mode="finetune", base=base,
                                log=lambda *_: None)

    kwargs = calls[0]["kwargs"]
    assert kwargs["epochs"] == 6
    assert kwargs["lbfgs_outer"] == 2
    assert kwargs["base_members"] is base.members
    assert kwargs["scalers"] == ("BSX", "BSY")
    assert kwargs["patience"] == 20
    assert kwargs["n_pde"] == 128
    assert kwargs["pde_every"] == 2
    assert kwargs["batch"] == 1024
    assert kwargs["lr"] == pytest.approx(8e-4)
    assert calls[0]["grid"].shape[0] == 10  # 只用验证窗口之前的数据
    assert isinstance(bundle, PinnBundle)
    assert bundle.source == "face"
    assert bundle.extra["epochs"] == 6
    assert bundle.extra["warm_start"] is True


def test_full_train_does_not_warm_start(monkeypatch):
    calls = []
    monkeypatch.setattr(pinn, "train_from_grid", _fake_train(calls))
    cfg = _cfg(epochs=50)
    adapter.train_face(cfg, _ctx(), first=10, mode="full", base=None, log=lambda *_: None)

    kwargs = calls[0]["kwargs"]
    assert kwargs["epochs"] == 50
    assert kwargs["lbfgs_outer"] == 5
    assert kwargs["base_members"] is None
    assert kwargs["scalers"] is None


def test_refit_none_returns_same_bundle(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("refit=none 不应重新训练")

    monkeypatch.setattr(pinn, "train_from_grid", fail)
    model = PinnBundle(members=[{"sd": {}}], sx="SX", sy="SY", q=0.5,
                       n_supports=5, history=3, half_w=1, train_rows=20,
                       grid_distance=0.865, grid_length=1.75, source="face")
    out = adapter.refit_face(_cfg(refit="none"), model, _ctx(), log=lambda *_: None)
    assert out is model


def test_refit_light_continues_from_current_weights(monkeypatch):
    calls = []
    monkeypatch.setattr(pinn, "train_from_grid", _fake_train(calls))
    model = PinnBundle(members=[{"sd": {}}], sx="SX", sy="SY", q=0.5,
                       n_supports=5, history=3, half_w=1, train_rows=20,
                       grid_distance=0.865, grid_length=1.75, source="face")

    bundle = adapter.refit_face(_cfg(refit="light", refit_epochs=2), model, _ctx(),
                                log=lambda *_: None)

    kwargs = calls[0]["kwargs"]
    assert kwargs["epochs"] == 2
    assert kwargs["no_lbfgs"] is True
    assert kwargs["lbfgs_outer"] == 1
    assert kwargs["base_members"] is model.members
    assert kwargs["scalers"] == (model.sx, model.sy)
    assert bundle.extra["mode"] == "refit_light"


def test_build_samples_vectorized_matches_loop():
    rng = np.random.default_rng(0)
    field = rng.normal(size=(15, 9))
    target = rng.normal(size=(15, 9))
    X1, y1, r1, c1 = pinn._build_samples_loop(field, target, history=4, half_w=2)
    X2, y2, r2, c2 = pinn.build_samples(field, target, history=4, half_w=2)
    assert np.array_equal(X1, X2)
    assert np.array_equal(y1, y2)
    assert np.array_equal(r1, r2)
    assert np.array_equal(c1, c2)
    assert X2.dtype == np.float32 and y2.dtype == np.float32


def test_trainer_kwargs_share_bench_and_training_parameters():
    kw = pinn.trainer_kwargs(epochs=3, patience=2, batch=1024, lr=8e-4,
                             n_pde=128, pde_every=2, lbfgs_outer=5,
                             device="cpu", history=8, half_w=2)
    assert kw["batch"] == 1024
    assert kw["lr"] == pytest.approx(8e-4)
    assert kw["n_pde"] == 128
    assert kw["pde_every"] == 2
    assert kw["lbfgs_outer"] == 5
    assert kw["history"] == 8 and kw["half_w"] == 2


def test_preprocess_cache_hit_and_invalidation(tmp_path, monkeypatch):
    path = tmp_path / "wide.xlsx"
    rows = []
    for cut in range(1, 9):
        rows.append([cut, 0.865 * cut, f"2026-11-{cut:02d} 08:00:00"]
                    + [30.0 + cut + s for s in range(4)])
    cols = ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#", "3#", "4#"]
    pd.DataFrame([cols] + rows).to_excel(path, index=False, header=False)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    monkeypatch.setattr(pinn, "CACHE", cache_dir)

    grid1, inp1, tgt1, stats1 = pinn.preprocess("raw", "causal", data=path)
    assert len(list(cache_dir.glob("preproc_*.npz"))) == 1
    grid2, inp2, tgt2, stats2 = pinn.preprocess("raw", "causal", data=path)
    assert np.array_equal(grid1.to_numpy(), grid2.to_numpy())
    assert np.array_equal(inp1, inp2)
    assert np.array_equal(tgt1, tgt2)
    assert stats1["n_clean"] == stats2["n_clean"]

    # 文件 mtime 变化后缓存键失效，应生成第二个缓存文件
    stamp = path.stat().st_mtime + 10
    import os
    os.utime(path, (stamp, stamp))
    pinn.preprocess("raw", "causal", data=path)
    assert len(list(cache_dir.glob("preproc_*.npz"))) == 2


def test_resolve_jobs_bounds():
    assert pinn._resolve_jobs(0, 1) == 1
    assert pinn._resolve_jobs(2, 3) == 2
    assert pinn._resolve_jobs(9, 3) == 3
    assert pinn._resolve_jobs(0, 3) <= 3


def test_lbfgs_uses_n_pde_points_and_outer_rounds(monkeypatch):
    torch = pytest.importorskip("torch")
    from sklearn.preprocessing import StandardScaler

    rng = np.random.default_rng(0)
    n, feat = 6, 9
    X = rng.normal(size=(n, feat)).astype(np.float32)
    y = (rng.normal(size=n) + 30).astype(np.float32)
    xy = np.column_stack([np.linspace(0, 1, n), np.linspace(0, 1, n)]).astype(np.float32)
    sx = StandardScaler().fit(X)
    sy = StandardScaler().fit(y.reshape(-1, 1))
    args = SimpleNamespace(
        device="cpu", history=2, half_w=1, seed=0, hidden=4, depth=2,
        ff_dim=2, ff_scale=1.0, skip_recent=True, D_init=0.1,
        loss="pure_mse", no_bc=True, train_frac=0.6, no_fluct=True,
        n_pde=3, lbfgs_outer=2, lam_lbfgs=30.0,
    )
    train = np.array([True, True, True, True, False, False])
    trainer = pinn.Trainer(args, X, y, xy, train, ~train, sx, sy, n, feat,
                           rids=None, clean=None)
    trainer.best_D = 0.4

    seen = {}
    original = pinn.pde_residual

    def spy(model, feats, coords, D, dmt=None, ridx=None):
        seen["n"] = int(feats.shape[0])
        return original(model, feats, coords, D, dmt=dmt, ridx=ridx)

    monkeypatch.setattr(pinn, "pde_residual", spy)

    calls = {"n": 0}

    class FakeLBFGS:
        def __init__(self, params, **kwargs):
            self.params = list(params)

        def zero_grad(self):
            pass

        def step(self, closure):
            calls["n"] += 1
            return closure().detach()

    monkeypatch.setattr(pinn.optim, "LBFGS", FakeLBFGS)
    trainer.train_lbfgs()

    assert calls["n"] == 2
    assert seen["n"] == 3
    assert torch.isfinite(torch.tensor(trainer.best_D))
