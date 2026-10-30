"""算法注册表、按算法的版本可用性与加载分派。"""
import json

import pytest

from yyzj.core import bundle
from yyzj.core.algorithms import ALGORITHMS, DEFAULT_MAIN, HgbPredictor, load_predictor
from yyzj.core.pb_hgb_model import HgbBundle


def _touch(path, *names, meta=None):
    path.mkdir(parents=True, exist_ok=True)
    for name in names:
        (path / name).write_bytes(b"x")
    if meta is not None:
        (path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_registry_names():
    assert set(ALGORITHMS) == {"rf_lstm", "pb_hgb"}
    assert DEFAULT_MAIN == "rf_lstm"
    assert "随机森林" in ALGORITHMS["rf_lstm"]
    assert "物理基线" in ALGORITHMS["pb_hgb"]


def test_missing_meta_algorithm_defaults_to_rf_lstm(tmp_path):
    """已有的 8 个历史版本没有 algorithm 字段：按 rf_lstm 兜底，不写迁移脚本。"""
    _touch(tmp_path / "v0001", "rf.joblib", "lstm.keras", meta={"version": "v0001"})
    assert bundle.algorithm_of(tmp_path, "v0001") == "rf_lstm"
    assert bundle.available(tmp_path, "v0001")
    assert bundle.strip(tmp_path, "v0001")
    assert (tmp_path / "v0001" / "meta.json").exists()
    assert not (tmp_path / "v0001" / "rf.joblib").exists()
    assert not bundle.available(tmp_path, "v0001")


def test_pb_hgb_version_only_needs_hgb_files(tmp_path):
    _touch(tmp_path / "v0002", "hgb_final.joblib", "hgb_quantile.joblib", "params_hgb.json",
           meta={"version": "v0002", "algorithm": "pb_hgb"})
    assert bundle.algorithm_of(tmp_path, "v0002") == "pb_hgb"
    assert bundle.available(tmp_path, "v0002")
    # 只删 pb_hgb 的权重与图，meta.json 保留
    assert bundle.strip(tmp_path, "v0002")
    assert (tmp_path / "v0002" / "meta.json").exists()
    assert not (tmp_path / "v0002" / "hgb_final.joblib").exists()
    assert not (tmp_path / "v0002" / "hgb_quantile.joblib").exists()
    assert not bundle.available(tmp_path, "v0002")


def test_unknown_algorithm_rejected(tmp_path):
    with pytest.raises(KeyError):
        load_predictor("nope", tmp_path, "v0001", None, None)


def test_hgb_predictor_validates_face(cfg):
    model = HgbBundle(reg=None, q10=None, q90=None, Q=0.0, burgers={}, n_supports=cfg.face.n_supports)
    predictor = HgbPredictor(cfg=cfg, db=None, model=model, version="v0001")
    assert predictor.lags == 0
    bad = HgbBundle(reg=None, q10=None, q90=None, Q=0.0, burgers={}, n_supports=cfg.face.n_supports - 1)
    with pytest.raises(ValueError):
        HgbPredictor(cfg=cfg, db=None, model=bad, version="v0001")
