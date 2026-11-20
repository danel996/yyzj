"""PB_HGB 平台接入：注册表、训练/推理链路与预测器。"""
from __future__ import annotations

import numpy as np

from algorithms.pb_hgb import bundle as hb
from algorithms.pb_hgb import models
from algorithms.pb_hgb.predictor import PbHgbPredictor
from tests._util import load_test_config
from yyzj.core.algorithm_spec import ALGORITHM_SPECS
from yyzj.core.algorithms import enabled_algorithms
from yyzj.storage.db import Db


def _cfg(tmp_path, n_supports=6, **overrides):
    base = {
        "train": {"lags": 3},
        "pb_hgb": {"hgb_max_iter": 5, "hgb_min_samples_leaf": 5},
    }
    base.update(overrides)
    return load_test_config(tmp_path, n_supports=n_supports, overrides=base)


def _matrix(rows: int = 30, supports: int = 6) -> np.ndarray:
    rng = np.random.default_rng(0)
    V = 30.0 + rng.normal(0, 3, size=(rows, supports))
    V[5, 2] = np.nan
    return V


def test_service_lists_four_algorithms(tmp_path):
    """服务状态返回 4 个算法，前端 algorithmOptions 据此渲染预测面板/曲面切换。"""
    from yyzj.server.service import Service

    cfg = _cfg(tmp_path)
    svc = Service(cfg, Db(cfg.db_path))
    svc.reload_model()
    info = svc.algorithms_info()
    assert {"RF_LSTM", "LightGBM", "PINN", "PB_HGB"} <= set(info)
    assert info["PB_HGB"]["version"] is None
    assert info["PB_HGB"]["reason"]


def test_pb_hgb_registered_and_enabled(tmp_path):
    """四个算法默认都启用，PB_HGB 的版本包文件清单完整。"""
    cfg = _cfg(tmp_path)
    assert set(enabled_algorithms(cfg)) >= {"RF_LSTM", "LightGBM", "PINN", "PB_HGB"}
    spec = ALGORITHM_SPECS["PB_HGB"]
    assert spec.package == "algorithms.pb_hgb"
    assert {"hgb.joblib", "low.joblib", "high.joblib", "meta.json"} <= set(spec.required_files)


def test_pb_hgb_train_predict_save_load(tmp_path):
    """训练、多步推理、评估与版本包读写走同一条链路。"""
    cfg = _cfg(tmp_path)
    V = _matrix()
    dt = np.full(len(V), 1.25)
    first = 24

    bundle = models.train_bundle(V[:first], dt[:first], cfg, log=lambda *_: None)
    y, lo, hi = bundle.predict_next(V, dt, 2)
    assert y.shape == lo.shape == hi.shape == (2, V.shape[1])
    assert np.isfinite(y).all()

    yt, yp, pers = models.evaluate_on(bundle, V, dt, first)
    assert yt.shape == yp.shape == pers.shape

    hb.save(bundle, tmp_path / "models", "v0001", {
        "mode": "full", "train_from_cut": 1, "train_to_cut": len(V),
        "includes_sim": False, "metrics": {"holdout_mae": 1.0},
    })
    loaded, meta = hb.load(tmp_path / "models", "v0001")
    assert meta["algorithm"] == "PB_HGB"
    assert loaded.predict_next(V, dt, 1)[0].shape == (1, V.shape[1])


def test_pb_hgb_predictor_reads_db_and_history(tmp_path):
    """预测器按基准刀读取库中历史，并支持 history 入参。"""
    cfg = _cfg(tmp_path, face={"n_supports": 6})
    db = Db(cfg.db_path)
    V = _matrix()
    for i, row in enumerate(V, start=1):
        db.insert_cut(cfg.face.id, i, i * cfg.face.step_m, f"2026-01-01 {i % 24:02d}:00:00",
                      [None if not np.isfinite(x) else float(x) for x in row],
                      "real", "auto_approved", {})
    bundle = models.train_bundle(V, np.full(len(V), 1.25), cfg, log=lambda *_: None)
    predictor = PbHgbPredictor(cfg=cfg, db=db, model=bundle, version="v0001")

    values, lo, hi = predictor.predict_for_cut(len(V))
    assert values.shape == lo.shape == hi.shape == (6,)
    assert predictor.predict_horizons(len(V), 3).shape == (3, 6)

    history = [{"values": [None if not np.isfinite(x) else float(x) for x in row],
                "cut_time": f"2026-01-01 {i % 24:02d}:00:00"} for i, row in enumerate(V, start=1)]
    assert predictor.predict_history(history, 2).shape == (2, 6)
