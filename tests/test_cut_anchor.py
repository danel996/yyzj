"""刀号标定：只影响下一刀、必须大于库内末刀、缺口记录与替换、分钟证据。"""
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app
from yyzj.storage.db import Db


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    return TestClient(create_app(cfg, background=False, store=cfg.store))


def _seed(rt, n=5):
    for i in range(1, n + 1):
        rt.db.insert_cut("40109", i, round(i * 0.865, 3), f"2026-11-18 10:{i:02d}:00",
                         [30.0 + i, 40.0 + i], "real", "approved", {})
    rt.db.set_numbering("40109", next_cut_no=n + 1, next_distance_m=round((n + 1) * 0.865, 4))


def test_anchor_records_gap_and_distance(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        info = client.get("/api/v1/faces/40109/anchor").json()
        assert info["last_cut"]["cut_no"] == 5
        assert info["current_cut"] == 5 and info["next_cut_no"] == 6
        assert info["min_anchor_cut"] == 6

        res = client.post("/api/v1/faces/40109/anchor", json={"anchor_cut": 8})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["next_cut_no"] == 9
        # 末刀 5 -> 标定 8：6、7、8 三刀未入库 + 下一刀 9，共 4 步
        assert body["next_distance_m"] == round(5 * 0.865 + 4 * 0.865, 4)
        assert body["applied_live"] is False
        assert rt.db.get_numbering("40109")["next_cut_no"] == 9
        gaps = rt.db.list_gaps("40109")
        assert len(gaps) == 1 and gaps[0]["confirmed_missing"] == 3
        assert rt.db.list_anchors("40109")[0]["anchor_cut"] == 8

        info = client.get("/api/v1/faces/40109/anchor").json()
        assert info["current_cut"] == 8 and info["next_cut_no"] == 9
        assert info["min_anchor_cut"] == 6     # 基准仍是库内末刀，不是上一次标定值


def test_anchor_must_exceed_last_cut(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        for cut in (4, 5):
            res = client.post("/api/v1/faces/40109/anchor", json={"anchor_cut": cut})
            assert res.status_code == 422
            assert res.json()["detail"] == "刀号必须大于库内末刀第 5 刀"
        assert rt.db.list_anchors("40109") == []


def test_reanchor_before_new_cut_replaces_gap(tmp_path):
    """新刀到来前重新标定（纠正手误）：旧标定的缺口作废，只留最后一次的。"""
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        assert client.post("/api/v1/faces/40109/anchor", json={"anchor_cut": 4200}).status_code == 200
        assert client.post("/api/v1/faces/40109/anchor", json={"anchor_cut": 9}).status_code == 200
        gaps = rt.db.list_gaps("40109")
        assert len(gaps) == 1 and gaps[0]["cuts_after"] == 9 and gaps[0]["confirmed_missing"] == 4
        assert rt.db.get_numbering("40109")["next_cut_no"] == 10
        # 改成最小合法值“末刀 + 1”：缺口只剩第 6 刀
        assert client.post("/api/v1/faces/40109/anchor", json={"anchor_cut": 6}).status_code == 200
        gaps = rt.db.list_gaps("40109")
        assert len(gaps) == 1 and gaps[0]["confirmed_missing"] == 1
        assert rt.db.get_numbering("40109")["next_cut_no"] == 7


def test_count_confirmed_cuts_ignores_legacy_gate(tmp_path):
    """编号门禁已取消：老库里遗留的 confirmed_until_cut 不再限制识别训练的刀数。"""
    db = Db(tmp_path / "var" / "yyzj.db")
    for i in (1, 2, 3):
        db.insert_cut("f", i, i * 0.865, "2026-11-18 10:00:00", [1.0], "real", "approved", {})
    db.set_numbering("f", confirmed_until_cut=2, numbering_confirmed=0)
    assert db.count_confirmed_cuts("f") == 3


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


def test_demo_start_endpoint_sends_next_cut_to_mock(tmp_path, monkeypatch):
    """演示面进入大屏：把“面的下一刀 + 演示出刀间隔”发给 mock；非演示面拒绝；连不上返回 502。"""
    from yyzj.ingest.opcua import client as opc_client

    sent = []

    async def fake_send(source, start_cut, hold_seconds):
        sent.append((start_cut, hold_seconds))
        return "running"

    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        url = "/api/v1/opc/demo/start?face=40109"
        monkeypatch.setattr(opc_client, "send_demo_start", fake_send)
        assert client.post(url).status_code == 409          # 现场面不是演示面
        rt.cfg.source.tag = "mock"
        rt.cfg.source.demo_cut_seconds = 30
        res = client.post(url)
        assert res.status_code == 200, res.text
        assert res.json()["start_cut"] == 6 and res.json()["mock_state_label"] == "回放中"
        assert sent == [(6, 30.0)]

        async def unreachable(source, start_cut, hold_seconds):
            raise ConnectionError("refused")

        monkeypatch.setattr(opc_client, "send_demo_start", unreachable)
        res = client.post(url)
        assert res.status_code == 502 and "opcua_mock_server.bat" in res.json()["detail"]
