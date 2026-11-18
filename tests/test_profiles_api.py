"""工作面配置 API：列表、详情、校验、保存、xlsx、检修和重启入口。"""
import json
import pathlib

from fastapi.testclient import TestClient

from tests._util import DEFAULT_HISTORY, load_test_config
from yyzj.server.app import create_app


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    return TestClient(create_app(cfg, background=False, store=cfg.store))


def _detail(client):
    return client.get("/api/v1/faces/40109").json()


def test_face_list_detail_and_status(tmp_path):
    with _client(tmp_path) as client:
        rows = client.get("/api/v1/faces").json()
        assert rows[0]["id"] == "40109" and rows[0]["loaded"] is True
        detail = _detail(client)
        assert isinstance(detail["revision"], int)
        assert detail["profile"]["id"] == "40109"
        status = client.get("/api/v1/opc/status").json()
        assert "maintenance" in status and "clock" in status
        assert "task_running" in status
        health = client.get("/api/v1/healthz").json()
        assert health["boot_id"]


def test_face_list_overview_fields(tmp_path):
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        for i in range(1, 4):
            rt.db.insert_cut("40109", i, i * 0.865, f"2026-11-13T12:0{i}:00",
                             [30.0 + i, 40.0 + i], "mock",
                             "pending" if i == 3 else "approved", {})
        rt.db.save_prediction("40109", 2, 1, "v1", [35.0, 45.0])
        rt.db.save_prediction("40109", 3, 2, "v1", [36.0, 46.0])
        row = client.get("/api/v1/faces").json()[0]
        assert row["pending_count"] == 1
        assert row["spark"] == [41.0, 42.0, 43.0]
        assert row["spark_pred"] == [None, 45.0, 46.0]
        assert row["spark_cut"] == 3
        assert row["source_configured"] is True
        assert row["history_imported"] is True
        health = client.get("/api/v1/healthz").json()
        assert isinstance(health["pid"], int)
        assert health["data_dir"] == "var/faces"
        assert health["data_writable"] is True


def test_face_opc_password_masked_and_preserved(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["source"] = dict(payload["source"])
        payload["source"]["password"] = "secret"
        payload["source"]["configured"] = True
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200
        source = _detail(client)["profile"]["source"]
        assert source["password"] == ""
        assert source["password_configured"] is True

        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["source"] = dict(payload["source"])
        payload["source"]["password"] = ""
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200
        row = client.app.state.store.get_face("40109")
        stored = row["source"]
        if isinstance(stored, str):
            stored = json.loads(stored)
        assert stored["password"] == "secret"


def test_face_hot_apply_and_restart_required(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["source"] = dict(payload["source"])
        payload["source"]["url"] = "opc.tcp://127.0.0.1:2"
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["restart_required"] == []
        assert "source.url" in data["applied"]["fields"]
        assert data["applied"]["reason"] == "inactive"

        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["algorithms"] = ["RF_LSTM"]
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200, res.text
        assert "algorithms" in res.json()["restart_required"]


def test_history_start_offset_hot_applies_without_cuts(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["recognizer"] = dict(payload["recognizer"])
        payload["recognizer"]["start_cut"] = 423
        payload["recognizer"]["base_distance_m"] = 365.03
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["restart_required"] == []
        assert "recognizer.start_cut" in data["applied"]["fields"]
        rt = client.app.state.registry.get("40109")
        assert rt.cfg.recognizer.start_cut == 423
        assert abs(rt.cfg.recognizer.base_distance_m - 365.03) < 1e-6


def test_history_start_offset_rebases_pre_history_candidates(tmp_path):
    """建面后先跑 OPC、state 已有候选刀但库里没刀：导入历史改起点不应被拦，state 按新起点重排。"""
    with _client(tmp_path) as client:
        detail = _detail(client)
        state_path = pathlib.Path(client.app.state.registry.get("40109").cfg.path(
            detail["profile"]["recognizer"]["state"]))
        state_path.parent.mkdir(parents=True, exist_ok=True)
        r = detail["profile"]["recognizer"]
        state_path.write_text(json.dumps({
            "supports": 172, "advance": detail["profile"]["step_m"],
            "decision_minutes": r["decision_minutes"],
            "pressure_min": r["pressure_min"], "pressure_max": r["pressure_max"],
            "fill_value": r["fill_value"],
            "start_cut": r["start_cut"], "base_distance_m": r["base_distance_m"],
            "events": [{"相对刀数": r["start_cut"], "推进距离_m": 0.865, "delivered": True}],
            "next_cut_no": r["start_cut"] + 1, "next_distance_m": 1.73,
        }, ensure_ascii=False), encoding="utf-8")
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["recognizer"] = dict(r, start_cut=401, base_distance_m=346.0)
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 200, res.text
        st = json.loads(state_path.read_text(encoding="utf-8"))
        assert st["events"] == []
        assert st["start_cut"] == 401 and st["base_distance_m"] == 346.0
        assert st["next_cut_no"] == 401


def test_face_training_state_before_training(tmp_path):
    with _client(tmp_path) as client:
        row = client.get("/api/v1/faces").json()[0]
        training = row["training"]
        # 历史未入库：还没有可训练的数据，先引导去“导入历史数据”。
        assert training["state"] == "no_history"
        assert training["ready"] == 0
        assert training["total"] == len(row["algorithms"]) > 0
        assert training["missing"] == row["algorithms"]


def test_face_create_without_maintenance_window(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["id"] = "nomaintenance"
        payload["name"] = "mock continuous"
        payload["recognizer"] = dict(payload["recognizer"])
        payload["recognizer"]["state"] = str(
            tmp_path / "var" / "faces" / "nomaintenance" / "state.json"
        )
        payload["recognizer"]["maintenance_start_hour"] = 0
        payload["recognizer"]["maintenance_end_hour"] = 0
        payload["source"] = dict(payload["source"])
        payload["source"]["index_end"] = 172
        res = client.post("/api/v1/faces", json=payload)
        assert res.status_code == 200, res.text
        saved = client.get("/api/v1/faces/nomaintenance").json()["profile"]["recognizer"]
        assert saved["maintenance_start_hour"] == 0
        assert saved["maintenance_end_hour"] == 0


def test_face_blocked_and_revision_conflict(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        payload["n_supports"] = 171
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 422
        assert any(e["field"] == "n_supports" for e in res.json()["detail"]["errors"])

        detail = _detail(client)
        store = client.app.state.store
        row = store.get_face("40109")
        row["name"] = "external edit"
        store.update_face("40109", row, row["revision"])
        payload = dict(detail["profile"])
        payload["revision"] = detail["revision"]
        res = client.put("/api/v1/faces/40109", json=payload)
        assert res.status_code == 409
        assert "current_revision" in res.json()["detail"]


def test_face_create_and_xlsx(tmp_path):
    with _client(tmp_path) as client:
        detail = _detail(client)
        payload = dict(detail["profile"])
        payload["id"] = "newface"
        payload["name"] = "new face"
        payload["recognizer"] = dict(payload["recognizer"])
        payload["recognizer"]["state"] = str(tmp_path / "var" / "faces" / "newface" / "state.json")
        payload["source"] = dict(payload["source"])
        payload["source"]["index_end"] = 172
        res = client.post("/api/v1/faces", json=payload)
        assert res.status_code == 200, res.text
        assert res.json()["restart_required"] == ["profile"]
        assert client.app.state.store.get_face("newface") is not None

        raw = pathlib.Path(DEFAULT_HISTORY).read_bytes()
        res = client.post(
            "/api/v1/faces/40109/history?filename=history.xlsx",
            content=raw, headers={"Content-Type": "application/octet-stream"},
        )
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["n_supports"] == 172
        assert data["cuts"] == 422
        assert data["imported"] == 422
        assert data["file"] == "history.xlsx"
        assert data["last_cut"] == 422
        assert abs(data["last_distance_m"] - 365.03) < 0.01
        assert data["suggested"]["step_m"] == 0.865
        assert data["suggested"]["start_cut"] == 423
        # 上传即入库：训练只读库，不再保留 xlsx 运行副本。
        rt = client.app.state.registry.get("40109")
        assert rt.db.max_cut("40109") == 422
        assert not (pathlib.Path(tmp_path) / "var" / "faces" / "40109" / "history.xlsx").exists()
        assert not (pathlib.Path(tmp_path) / "var" / "faces" / "new").exists()

        # 每面只允许导入一次：第二次上传必须被拒。
        res = client.post(
            "/api/v1/faces/40109/history?filename=history.xlsx",
            content=raw, headers={"Content-Type": "application/octet-stream"},
        )
        assert res.status_code == 409, res.text


def test_refresh_seconds_floor_depends_on_mock(tmp_path):
    """采集周期下限：mock 可压到 0.2 秒，现场面仍强制 >= 1 秒。"""
    from tests._util import face_payload
    from yyzj.config_store import ConfigStore
    from yyzj.server import profiles as profile_service

    store = ConfigStore(tmp_path / "config" / "yyzj.db")
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    for tag, value, ok in (("mock", 0.5, True), ("opcua", 0.5, False),
                           ("mock", 0.1, False), ("opcua", 1.0, True)):
        payload = face_payload(tmp_path, fid="x", n_supports=172)
        payload["source"]["tag"] = tag
        payload["source"]["refresh_seconds"] = value
        res = profile_service.validate_payload(cfg, payload, None, None, store)
        assert res["ok"] is ok, (tag, value, res["errors"])


def test_maintenance_and_restart_endpoints(tmp_path):
    with _client(tmp_path) as client:
        assert client.post("/api/v1/opc/maintenance?action=resume").status_code == 409
        res = client.post("/api/v1/opc/maintenance?action=auto")
        assert res.status_code == 200
        res = client.post("/api/v1/system/restart", json={"confirm": True})
        assert res.status_code == 409
