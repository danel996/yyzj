"""刀号下限：识别 state 重置/丢失后，下一刀不得低于“库内末刀 + 1”；同号不同刀要告警。"""
import pytest
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.ingest.opcua import loop
from yyzj.server.app import create_app
from yyzj.server.service import Service
from yyzj.storage.db import Db

SNAPSHOT = "40109-20261108"
A = [20.0, 21.0, 22.0, 23.0]
B = [30.0, 31.0, 32.0, 33.0]


def _frame(values, t):
    import pandas as pd
    return pd.DataFrame([
        {"采集时间": t, "轮次": 1, "支架编号": i + 1, "左前立柱压力": v, "右前立柱压力": v,
         "异常": "", "源时间": None}
        for i, v in enumerate(values)])


def _cfg_with_cuts(tmp_path, last_cut=900):
    cfg = load_test_config(tmp_path, n_supports=4, recognizer_id=SNAPSHOT)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0
    db = Db(cfg.db_path)
    for no in (399, 400, last_cut):
        db.insert_cut(cfg.face.id, no, round(no * 0.865, 3), f"2026-11-18 0{no % 10}:00:00",
                      A, "history", "auto_approved", {})
    # 编号状态停在导入历史时的值：正常出刀期间它不会前进
    db.set_numbering(cfg.face.id, next_cut_no=401, next_distance_m=round(401 * 0.865, 4))
    return cfg, db


def test_fresh_state_is_raised_to_db_floor(tmp_path):
    """换识别器/state 丢失：全新 state 加落后的编号状态，下一刀仍须接在库内末刀之后。"""
    cfg, db = _cfg_with_cuts(tmp_path)
    numbering = db.get_numbering(cfg.face.id)
    svc = loop.make_recognizer(cfg, True, numbering, db)
    snap = svc.numbering_snapshot()
    assert snap["next_cut_no"] == 901
    assert snap["next_distance_m"] == pytest.approx(900 * 0.865 + cfg.face.step_m)


def test_leading_anchor_is_kept(tmp_path):
    """标定跳号后编号状态领先库内末刀：保持标定值，不被下限拉回。"""
    cfg, db = _cfg_with_cuts(tmp_path)
    db.set_numbering(cfg.face.id, next_cut_no=950, next_distance_m=950 * 0.865)
    svc = loop.make_recognizer(cfg, True, db.get_numbering(cfg.face.id), db)
    assert svc.numbering_snapshot()["next_cut_no"] == 950


def test_new_cut_after_reset_is_not_dropped(tmp_path):
    """端到端：state 重置后识别出的下一刀能真正入库，而不是撞号被忽略。"""
    cfg, db = _cfg_with_cuts(tmp_path)
    svc = loop.make_recognizer(cfg, True, db.get_numbering(cfg.face.id), db)
    for t in ("01", "02"):
        svc.ingest(_frame(B, f"2026-11-19 10:00:{t}"))
    events = svc.take_new_events()
    assert [e["相对刀数"] for e in events] == [901]


def test_same_number_different_cut_raises_alert(cfg, tmp_path):
    """同号不同刀（进刀时间不同）：不入库，但给出持久化告警，不再只打 info 日志。"""
    db = Db(tmp_path / "collide.db")
    svc = Service(cfg, db)
    n = cfg.face.n_supports
    db.insert_cut(cfg.face.id, 5, 5.0, "2025-01-01 05:00:00", [10.0] * n, "sim", "auto_approved", {})

    same = svc.ingest_cut({"cut_no": 5, "distance_m": 5.0, "cut_time": "2025-01-01 05:00:00",
                           "values": [10.0] * n}, "sim")
    assert same == []                                   # 同一刀重复交付：幂等，静默忽略

    msgs = svc.ingest_cut({"cut_no": 5, "distance_m": 5.0, "cut_time": "2025-03-01 08:00:00",
                           "values": [20.0] * n}, "sim")
    alerts = [d for t, d in msgs if t == "alert"]
    assert len(alerts) == 1 and alerts[0]["level"] == 2 and "刀号冲突" in alerts[0]["msg"]
    assert db.get_cut(cfg.face.id, 5)["cut_time"] == "2025-01-01 05:00:00"   # 库内原数据不被覆盖


def test_demo_start_uses_db_floor_when_numbering_is_stale(tmp_path, monkeypatch):
    """演示面：库里已出到第 8 刀而编号状态仍是 6，mock 应从第 9 刀开始，不能从头重放。"""
    from yyzj.ingest.opcua import client as opc_client

    sent = []

    async def fake_send(source, start_cut, hold_seconds):
        sent.append(start_cut)
        return "running"

    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        rt = client.app.state.registry.get("40109")
        for i in range(1, 9):
            rt.db.insert_cut("40109", i, round(i * 0.865, 3), f"2026-11-18 10:{i:02d}:00",
                             [30.0, 40.0], "real", "approved", {})
        rt.db.set_numbering("40109", next_cut_no=6, next_distance_m=round(6 * 0.865, 4))
        rt.cfg.source.tag = "mock"
        rt.cfg.source.demo_cut_seconds = 30
        monkeypatch.setattr(opc_client, "send_demo_start", fake_send)
        res = client.post("/api/v1/opc/demo/start?face=40109")
        assert res.status_code == 200, res.text
        assert res.json()["start_cut"] == 9 and sent == [9]
