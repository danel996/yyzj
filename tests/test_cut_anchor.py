"""刀号锚点：向前/回溯、缺口、确认门禁、预测/版本迁移与分钟证据。"""
from datetime import datetime

from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app
from yyzj.server.numbering import estimate_missed, production_hours
from yyzj.storage.db import Db
from yyzj.trainer.core import _confirmed_cuts


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    return TestClient(create_app(cfg, background=False, store=cfg.store))


def _seed(rt, n=5, *, until=5, confirmed=1, predictions=False):
    for i in range(1, n + 1):
        rt.db.insert_cut("40109", i, round(i * 0.865, 3), f"2026-11-18 10:{i:02d}:00",
                         [30.0 + i, 40.0 + i], "real", "approved", {})
    rt.db.set_numbering("40109", confirmed_until_cut=until, numbering_confirmed=confirmed,
                        next_cut_no=n + 1, next_distance_m=round((n + 1) * 0.865, 4))
    if predictions:
        rt.db.save_prediction("40109", 6, 5, "v1", [31.0, 41.0])
        rt.db.add_version("v0001", "40109", "active", "full", 1, 5, False, {}, algorithm="RF_LSTM")


def test_anchor_forward_records_gap_and_distance(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        info = client.get("/api/v1/faces/40109/anchor").json()
        assert info["last_cut"]["cut_no"] == 5
        assert info["next_cut_no"] == 6
        assert info["numbering"]["numbering"] == "confirmed"

        res = client.post("/api/v1/faces/40109/anchor", json={
            "anchor_cut": 8, "operator": "张三", "note": "班报 8 刀", "mode": "forward"})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["next_cut_no"] == 9
        # 距上一刀 5 -> 锚点 8：补 3 刀 + 下一刀 1 刀
        assert body["next_distance_m"] == round(5 * 0.865 + 4 * 0.865, 4)
        assert body["applied_live"] is False
        state = rt.db.get_numbering("40109")
        assert state["next_cut_no"] == 9
        gaps = rt.db.list_gaps("40109")
        assert gaps[0]["confirmed_missing"] == 3
        assert rt.db.list_anchors("40109")[0]["anchor_cut"] == 8

        # 再次查询应反映最新下一刀
        info = client.get("/api/v1/faces/40109/anchor").json()
        assert info["next_cut_no"] == 9


def test_anchor_forward_rejects_smaller_number(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        res = client.post("/api/v1/faces/40109/anchor",
                          json={"anchor_cut": 4, "mode": "forward"})
        assert res.status_code == 422
        assert "驳回" in res.json()["detail"]


def test_anchor_retro_then_confirm_freezes(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        # burn-in：没有历史确认水位
        _seed(rt, until=0, confirmed=0, predictions=True)
        res = client.post("/api/v1/faces/40109/anchor",
                          json={"anchor_cut": 7, "mode": "retro", "operator": "李四"})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["next_cut_no"] == 8
        assert body["changed"]["cuts"] == 5
        cuts = rt.db.list_cuts("40109", limit=10)
        assert [c["cut_no"] for c in cuts] == [3, 4, 5, 6, 7]
        assert cuts[-1]["distance_m"] == round(7 * 0.865, 3)
        # 预测与版本区间一起平移
        assert rt.db.get_predictions("40109", 8), "prediction 6 -> 8"
        assert rt.db.active_version("40109")["train_to_cut"] == 7
        assert list(rt.db.path.parent.glob("renumber-*.db")), "回溯前应有整库快照"

        confirm = client.post("/api/v1/faces/40109/numbering/confirm", json={})
        assert confirm.status_code == 200, confirm.text
        assert confirm.json()["confirmed_until_cut"] == 7
        assert rt.db.get_numbering("40109")["numbering_confirmed"] == 1

        frozen = client.post("/api/v1/faces/40109/anchor",
                             json={"anchor_cut": 8, "mode": "retro"})
        assert frozen.status_code == 409


def test_confirm_requires_data(tmp_path):
    with _client(tmp_path) as client:
        res = client.post("/api/v1/faces/40109/numbering/confirm", json={})
        assert res.status_code == 422


def test_renumber_apply_avoids_primary_key_collision(tmp_path):
    db = Db(tmp_path / "var" / "yyzj.db")
    for i in (1, 2, 3, 4):
        db.insert_cut("f", i, i * 0.865, "2026-11-18 10:00:00", [1.0], "real", "approved", {})
    db.save_prediction("f", 3, 2, "v1", [1.0])
    db.add_version("v0001", "f", "active", "full", 1, 4, False, {}, algorithm="RF_LSTM")
    out = db.renumber_apply("f", 3, 1, 0.865)
    assert out["cuts"] == 2
    rows = db.list_cuts("f", limit=10)
    assert [c["cut_no"] for c in rows] == [1, 2, 4, 5]
    assert rows[-1]["distance_m"] == round(5 * 0.865, 3)
    assert db.get_predictions("f", 4) and not db.get_predictions("f", 3)
    assert db.active_version("f")["train_from_cut"] == 1
    assert db.active_version("f")["train_to_cut"] == 5


def test_training_gate_only_uses_confirmed_cuts(tmp_path):
    db = Db(tmp_path / "var" / "yyzj.db")
    for i in (1, 2, 3):
        db.insert_cut("f", i, i * 0.865, "2026-11-18 10:00:00", [1.0], "real", "approved", {})
    db.set_numbering("f", confirmed_until_cut=2, numbering_confirmed=0)
    assert [c["cut_no"] for c in _confirmed_cuts(db, "f", db.all_cuts("f"))] == [1, 2]
    db.confirm_numbering("f", 3)
    assert [c["cut_no"] for c in _confirmed_cuts(db, "f", db.all_cuts("f"))] == [1, 2, 3]


def test_minutes_evidence_upsert_and_prune(tmp_path):
    db = Db(tmp_path / "var" / "yyzj.db")
    db.upsert_minute("f", "2026-11-18 10:00:00", [1.0, None], [2.0, None])
    db.upsert_minute("f", "2026-11-18 10:00:00", [1.5, 2.5], [2.5, 3.5])
    db.upsert_minute("f", "2026-11-18 10:01:00", [1.0], [2.0])
    rows = db.list_minutes("f")
    assert len(rows) == 2
    assert rows[0]["left"] == [1.5, 2.5]
    assert db.prune_minutes("f", "2026-11-18 10:01:00") == 1
    assert len(db.list_minutes("f")) == 1


def test_production_hours_excludes_maintenance():
    start = datetime(2026, 11, 18, 6, 0, 0)
    end = datetime(2026, 11, 18, 18, 0, 0)
    assert production_hours(start, end, 8, 16) == 4.0
    # 关闭检修 = 全部生产
    assert production_hours(start, end, 0, 0) == 12.0
    # 跨零点 22-6
    s2 = datetime(2026, 11, 18, 20, 0, 0)
    e2 = datetime(2026, 11, 19, 10, 0, 0)
    assert production_hours(s2, e2, 22, 6) == 6.0


def test_estimate_missed_returns_range():
    now = datetime(2026, 11, 18, 12, 0, 0)
    last = datetime(2026, 11, 18, 8, 0, 0)   # 全在检修窗内
    est = estimate_missed(last, now, start_hour=8, end_hour=16, nominal_minutes=90)
    assert est["production_hours"] == 0.0
    assert est["missed"] == 0
