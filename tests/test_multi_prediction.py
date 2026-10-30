"""多算法并行推理与评分：两条曲线、消息结构、按算法 MAE、缺数据算法被跳过。"""
import numpy as np
import pytest

from yyzj.config import ROOT, load_config
from yyzj.core.algorithms import DEFAULT_MAIN, P5Unavailable, title
from yyzj.server.service import Service
from yyzj.storage.db import Db


class StubPredictor:
    """替身：不依赖 RF/LSTM 或 5 分钟矩阵，只按固定值返回下一刀。"""

    lags = 5

    def __init__(self, value, lo=None, hi=None):
        self.value, self.lo, self.hi = value, lo, hi

    def predict_for_cut(self, base_cut: int):
        n = self.value.shape[0]
        lo = None if self.lo is None else np.full(n, self.lo, dtype=float)
        hi = None if self.hi is None else np.full(n, self.hi, dtype=float)
        return self.value.copy(), lo, hi


class MissingPredictor(StubPredictor):
    def predict_for_cut(self, base_cut: int):
        raise P5Unavailable("缺 5 分钟数据（截止 2025-12-30 17:45:00）")


def _record(algorithm: str, predictor, version: str) -> dict:
    return {"predictor": predictor, "version": version,
            "meta": {"version": version, "algorithm": algorithm, "created_at": None},
            "title": title(algorithm)}


@pytest.fixture()
def svc(tmp_path):
    cfg = load_config(ROOT / "config.toml", overrides={
        "paths": {"var_dir": str(tmp_path / "var")},
        "review": {"sample_rate": 0, "escalate_on_regression": False, "dev_supports": 0,
                   "pending_block_alert": 999},
    })
    db = Db(cfg.db_path)
    n = cfg.face.n_supports
    db.insert_cut(cfg.face.id, 1, 1.0, "2026-01-01 00:00:00", [30.0] * n, "sim", "auto_approved",
                  {"ok": True, "issues": []})
    service = Service(cfg, db)
    return service, cfg, db, n


def _install(svc, n, rf=31.0, hgb=35.0, hgb_missing=False, only=None):
    rf_pred = StubPredictor(np.full(n, rf))
    hgb_pred = MissingPredictor(np.full(n, hgb)) if hgb_missing else StubPredictor(np.full(n, hgb), hgb - 1, hgb + 1)
    # pb_hgb 故意插在前面：若顶层误用 series[0]，下面的断言会变红
    svc.models = {
        "pb_hgb": _record("pb_hgb", hgb_pred, "v9002"),
        "rf_lstm": _record("rf_lstm", rf_pred, "v9001"),
    }
    if only:
        svc.models = {a: r for a, r in svc.models.items() if a in only}
    svc.model, svc.model_meta = rf_pred, _record("rf_lstm", rf_pred, "v9001")["meta"]
    return svc


def test_two_algorithms_produce_series(svc):
    service, cfg, db, n = svc
    _install(service, n)
    msgs = service.refresh_prediction()
    assert len(msgs) == 1 and msgs[0][0] == "prediction"
    data = msgs[0][1]

    assert [s["algorithm"] for s in data["series"]] == ["pb_hgb", "rf_lstm"]
    for series in data["series"]:
        assert len(series["values"]) == n
    assert data["series"][0]["lo"] is not None and data["series"][0]["hi"] is not None
    assert data["series"][1]["lo"] is None
    # 顶层 values 取 DEFAULT_MAIN，而不是 series[0]
    assert data["model_version"] == "v9001"
    assert data["values"] == [round(31.0, 3)] * n
    assert data["missing"] == {} and data["primary_missing"] is False
    assert sorted(db.get_predictions(cfg.face.id, data["target_cut"]).keys()) == ["pb_hgb", "rf_lstm"]


def test_missing_algorithm_is_skipped(svc):
    service, cfg, db, n = svc
    _install(service, n, hgb_missing=True)
    data = service.refresh_prediction()[0][1]
    assert [s["algorithm"] for s in data["series"]] == ["rf_lstm"]
    assert "pb_hgb" in data["missing"] and "缺 5 分钟数据" in data["missing"]["pb_hgb"]
    # 缺数据不影响主算法写入与顶层结构
    assert data["model_version"] == "v9001"
    assert db.get_prediction(cfg.face.id, data["target_cut"], "pb_hgb") is None


def test_scoring_per_algorithm(svc):
    service, cfg, db, n = svc
    _install(service, n)
    target = service.refresh_prediction()[0][1]["target_cut"]

    # 下一刀实测 32 MPa：rf_lstm 差 1 MPa、pb_hgb 差 3 MPa；
    # 若两个算法串用同一个预测值计分，下面的 3.0 会变红
    msgs = service.ingest_cut({"cut_no": target, "distance_m": 2.0,
                               "cut_time": "2026-01-01 01:00:00", "values": [32.0] * n}, "sim")
    evaluation = [m[1] for m in msgs if m[0] == "evaluation"]
    assert len(evaluation) == 1
    ev = evaluation[0]
    assert ev["algorithm"] == DEFAULT_MAIN and ev["model_version"] == "v9001"
    assert set(ev["by_algorithm"]) == {"rf_lstm", "pb_hgb"}
    assert ev["by_algorithm"]["rf_lstm"]["mae"] == pytest.approx(1.0)
    assert ev["by_algorithm"]["pb_hgb"]["mae"] == pytest.approx(3.0)
    assert ev["by_algorithm"]["pb_hgb"]["model_version"] == "v9002"
    assert db.live_mae(cfg.face.id)["n"] == 1
    assert db.live_mae(cfg.face.id, algorithm="pb_hgb")["n"] == 1


def test_primary_missing_keeps_top_level_empty(svc):
    """只启用/加载 pb_hgb 时，顶层不能拿它冒充主算法。"""
    service, cfg, db, n = svc
    _install(service, n, only={"pb_hgb"})
    data = service.refresh_prediction()[0][1]
    assert [s["algorithm"] for s in data["series"]] == ["pb_hgb"]
    assert data["model_version"] is None
    assert data["values"] == []
    assert data["primary_missing"] is True


def test_alert_only_from_main_algorithm(svc):
    service, cfg, db, n = svc
    danger = load_config(ROOT / "config.toml").alerts.danger_mpa
    _install(service, n, rf=danger + 2, hgb=danger + 5)
    msgs = service.refresh_prediction()
    alerts = [m[1] for m in msgs if m[0] == "alert"]
    assert len(alerts) == 1, "两条曲线不能各推一遍超阈值告警"
    assert title("rf_lstm") in alerts[0]["msg"]
    assert title("pb_hgb") not in alerts[0]["msg"]
