"""重新演示：回滚到历史末刀、保留模型，不重建工作面。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app


class _Predictor:
    def predict_for_cut(self, cut_no):
        return np.array([1.0, 2.0]), None, None


def _seed(rt, *, includes_sim: bool = False, train_to: int = 5) -> None:
    db, fid = rt.db, rt.face_id
    for cut in range(1, 6):
        db.insert_cut(fid, cut, round(cut * 0.865, 3), f"2025-11-07 0{cut}:00:00",
                      [30.0 + cut, 30.0 + cut], "history", "auto_approved",
                      {"ok": True}, [])
    for cut in range(6, 9):
        db.insert_cut(fid, cut, round(cut * 0.865, 3), f"2025-11-07 0{cut}:00:00",
                      [30.0 + cut, 30.0 + cut], "mock", "auto_approved",
                      {"ok": True}, [])
    db.set_numbering(fid, confirmed_until_cut=5, numbering_confirmed=0,
                     next_cut_no=6, next_distance_m=round(5 * 0.865 + 0.865, 4))
    db.add_version("v0001", fid, "active", "full", 1, train_to, includes_sim,
                   {}, algorithm="LightGBM")
    db.save_prediction(fid, 6, 5, "v0001", [1.0, 2.0], algorithm="LightGBM")
    db.save_prediction(fid, 9, 8, "v0001", [1.0, 2.0], algorithm="LightGBM")
    db.add_anchor(fid, 8, 7.0)
    db.add_gap(fid, "2026-01-01 00:00:00", cuts_before=5)
    db.upsert_minute(fid, "2026-01-01 00:00:00", [1.0, 2.0], [1.0, 2.0])
    db.add_event("alert", {"msg": "old"})
    rt.svc.models["LightGBM"] = {
        "predictor": _Predictor(), "meta": {}, "version": "v0001", "title": "LightGBM",
    }


def _app(tmp_path, monkeypatch, *, includes_sim: bool = False, train_to: int = 5):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2,
                           algorithms=["LightGBM"])
    app = create_app(cfg, background=False, store=cfg.store)
    rt = app.state.registry.get("40109")
    rt.cfg.source.demo_cut_seconds = 30.0
    _seed(rt, includes_sim=includes_sim, train_to=train_to)

    monkeypatch.setattr(
        "yyzj.server.app.profile_service._prediction_ready",
        lambda cfg_, db_: {"LightGBM": True})

    calls: list = []

    async def fake_reset(source):
        calls.append(source.url)
        return {"state": "waiting", "cut_index": 0}

    monkeypatch.setattr("yyzj.ingest.opcua.client.send_demo_reset", fake_reset)
    return app, rt, calls


def test_demo_reset_rewinds_to_history_and_keeps_model(tmp_path, monkeypatch):
    app, rt, calls = _app(tmp_path, monkeypatch)
    db = rt.db
    with TestClient(app) as client:
        res = client.post("/api/v1/opc/demo/reset",
                          params={"face": "40109", "confirm": "40109"})
        assert res.status_code == 200, res.text
        body = res.json()

    assert calls == [rt.cfg.source.url]
    assert body["deleted"] == {"cuts": 3, "predictions": 2, "anchors": 1,
                               "gaps": 1, "minutes": 1, "alerts": 1}
    assert body["history_max_cut"] == 5 and body["start_cut"] == 6
    assert Path(body["backup"]).is_file()

    assert db.max_cut("40109") == 5
    assert {c["source"] for c in db.all_cuts("40109")} == {"history"}
    numbering = db.get_numbering("40109")
    assert numbering["next_cut_no"] == 6
    assert numbering["next_distance_m"] == pytest.approx(5.19)
    assert db.list_anchors("40109") == []
    assert db.list_gaps("40109") == []
    assert db.list_minutes("40109") == []
    assert db.recent_alerts(50) == []
    # 模型和模型版本原地保留；M+1 的预测已重建
    assert db.active_version("40109", "LightGBM")["version"] == "v0001"
    pred = db.get_predictions("40109", 6)["LightGBM"]
    assert pred["target_cut"] == 6 and pred["mae"] is None
    assert db.get_predictions("40109", 9) == {}
    assert rt.svc.latest_prediction["target_cut"] == 6


def test_demo_reset_blocks_model_that_saw_demo_cuts(tmp_path, monkeypatch):
    app, rt, calls = _app(tmp_path, monkeypatch, includes_sim=True, train_to=8)
    db = rt.db
    with TestClient(app) as client:
        res = client.post("/api/v1/opc/demo/reset",
                          params={"face": "40109", "confirm": "40109"})
        assert res.status_code == 409, res.text
        assert "不能保留" in res.text

    assert calls == []
    assert db.max_cut("40109") == 8
    assert db.active_version("40109", "LightGBM")["includes_sim"] is True
