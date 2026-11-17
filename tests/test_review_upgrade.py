"""审核模式风险升级：确定性抽样、剔除占比、回归/偏差升级。"""
from dataclasses import replace

from fastapi.testclient import TestClient

from yyzj.server.app import create_app
from yyzj.server.service import Service, _review_status, _sampled_cut
from yyzj.storage.db import Db


def _cfg(cfg, **review):
    return replace(cfg, review=replace(cfg.review, **review))


def _qc(**kw):
    base = {"ok": True, "issues": [], "bad_supports": [], "excluded": []}
    base.update(kw)
    return base


def _insert(db, cfg, cut_no, values, status="auto_approved"):
    return db.insert_cut(cfg.face.id, cut_no, float(cut_no), f"2025-01-01 0{cut_no}:00:00", values,
                         "sim", status, _qc(), [])


def test_sampling_is_deterministic_and_in_expected_range(cfg):
    assert _sampled_cut(123, 0) is False
    assert _sampled_cut(123, 1) is True
    assert _sampled_cut(123, 0.04) == _sampled_cut(123, 0.04)
    hits = sum(_sampled_cut(n, 0.04) for n in range(1, 1001))
    assert 30 <= hits <= 50, f"sample_rate=0.04 在 1000 刀中抽到 {hits}，超出 30–50"


def test_review_status_risk_upgrade(cfg):
    base = _qc()
    n = cfg.face.n_supports
    no_sample = _cfg(cfg, sample_rate=0)

    assert _review_status(no_sample, base, "hybrid", 1) == ("auto_approved", None)
    assert _review_status(no_sample, base, "manual", 1) == ("pending", "manual")
    assert _review_status(no_sample, _qc(ok=False, issues=[{"rule": "order"}]), "hybrid", 1) == ("pending", "order")

    # 8.7%（15/172）超过软线 8%，转待审；7.6%（13/172）仍自动通过
    assert _review_status(no_sample, _qc(excluded=list(range(1, 16))), "hybrid", 1) == (
        "pending", "excluded_ratio")
    assert _review_status(no_sample, _qc(excluded=list(range(1, 14))), "hybrid", 1) == ("auto_approved", None)

    sampled = next(n for n in range(1, 1001) if _sampled_cut(n, 0.04))
    with_sample = _cfg(cfg, sample_rate=0.04)
    assert _review_status(with_sample, base, "hybrid", sampled) == ("pending", "sampled")
    not_sampled = next(n for n in range(1, 1001) if not _sampled_cut(n, 0.04))
    assert _review_status(with_sample, base, "hybrid", not_sampled) == ("auto_approved", None)


def test_excluded_ratio_upgrade_alert_stays_level0(cfg, tmp_path):
    """15 个支架（8.7%）被自动剔除 → 待审，但告警仍是 0 级剔除通知，不是红色质检异常。"""
    c = _cfg(cfg, sample_rate=0, escalate_on_regression=False, dev_supports=0)
    db = Db(tmp_path / "review.db")
    svc = Service(c, db)
    n = c.face.n_supports
    base = [10.0] * n
    _insert(db, c, 1, base)

    values = list(base)
    for i in range(15):
        values[i] = 30.0  # 与上一刀相差 20 MPa，触发 jump 自动剔除
    msgs = svc.ingest_cut({"cut_no": 2, "distance_m": 2.0, "cut_time": "2025-01-01 02:00:00",
                           "values": values}, "sim")

    row = db.get_cut(c.face.id, 2)
    assert row["status"] == "pending"
    assert row["qc"]["review_reason"] == "excluded_ratio"
    alerts = [d for t, d in msgs if t == "alert"]
    assert any(a["level"] == 0 for a in alerts)
    assert any(a["level"] == 0 and "已自动忽略" in a["msg"] for a in alerts)
    assert not any(a["level"] >= 1 and "数据质检" in a["msg"] for a in alerts)
    assert any(t == "review_pending" for t, _ in msgs)


def test_regression_escalates_current_cut(cfg, tmp_path):
    c = _cfg(cfg, sample_rate=0, escalate_on_regression=True, dev_supports=0)
    db = Db(tmp_path / "regression.db")
    svc = Service(c, db)
    n = c.face.n_supports
    _insert(db, c, 1, [35.0] * n)
    db.confirm_numbering(c.face.id, 3)   # 编号已确认，才参与评分升级
    db.save_prediction(c.face.id, 2, 1, "v0001", [30.0] * n)
    db.save_prediction(c.face.id, 3, 2, "v0001", [30.0] * n)

    svc.ingest_cut({"cut_no": 2, "distance_m": 2.0, "cut_time": "2025-01-01 02:00:00",
                    "values": [40.0] * n}, "sim")
    assert db.get_cut(c.face.id, 2)["status"] == "auto_approved"

    svc.ingest_cut({"cut_no": 3, "distance_m": 3.0, "cut_time": "2025-01-01 03:00:00",
                    "values": [45.0] * n}, "sim")
    row = db.get_cut(c.face.id, 3)
    assert row["status"] == "pending"
    assert row["qc"]["review_reason"] == "regression"


def test_deviation_escalates_current_cut(cfg, tmp_path):
    c = _cfg(cfg, sample_rate=0, escalate_on_regression=False, dev_mpa=4.0, dev_supports=12)
    db = Db(tmp_path / "deviation.db")
    svc = Service(c, db)
    n = c.face.n_supports
    _insert(db, c, 1, [30.0] * n)
    db.confirm_numbering(c.face.id, 2)   # 编号已确认，才参与偏差升级
    db.save_prediction(c.face.id, 2, 1, "v0001", [30.0] * n)

    values = [30.0] * n
    for i in range(12):
        values[i] = 34.0  # 偏差 4 MPa，不应触发 jump；34 < 预警阈值 35
    svc.ingest_cut({"cut_no": 2, "distance_m": 2.0, "cut_time": "2025-01-01 02:00:00",
                    "values": values}, "sim")

    row = db.get_cut(c.face.id, 2)
    assert row["status"] == "pending"
    assert row["qc"]["review_reason"] == "deviation"


def test_batch_reject_endpoint(cfg, tmp_path):
    c = replace(cfg, paths=replace(cfg.paths, workspaces_dir=str(tmp_path)))
    app = create_app(c, background=False)
    with TestClient(app) as client:
        db = app.state.svc.db
        n = c.face.n_supports
        for cut_no in (1, 2, 3):
            db.insert_cut(c.face.id, cut_no, float(cut_no), f"2025-01-01 0{cut_no}:00:00",
                          [30.0] * n, "sim", "pending", _qc(), [])

        r = client.post("/api/v1/review/batch-reject", json={"cut_nos": [1, 2]})
        assert r.status_code == 200 and r.json()["rejected"] == 2
        assert db.get_cut(c.face.id, 1)["status"] == "rejected"
        assert db.get_cut(c.face.id, 2)["status"] == "rejected"
        assert db.get_cut(c.face.id, 3)["status"] == "pending"

        r = client.post("/api/v1/review/batch-reject", json={"all_pending": True, "reason": "统一原因"})
        assert r.status_code == 200 and r.json()["rejected"] == 1
        cut = db.get_cut(c.face.id, 3)
        assert cut["status"] == "rejected" and cut["reason"] == "统一原因"
