"""工作面 CRUD、任务、重置、系统配置。"""
import pathlib

from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    return TestClient(create_app(cfg, background=False, store=cfg.store)), cfg


def test_bootstrap_job_is_queued(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        res = client.post("/api/v1/faces/40109/bootstrap", json={"algorithms": ["RF_LSTM"], "force": True})
        assert res.status_code == 200, res.text
        job = res.json()["job"]
        assert job["status"] == "queued" and job["kind"] == "bootstrap"
        jobs = client.get("/api/v1/jobs?face=40109").json()
        assert jobs[0]["id"] == job["id"]
        # 同面重复提交被拒绝
        res = client.post("/api/v1/faces/40109/bootstrap", json={"algorithms": ["RF_LSTM"]})
        assert res.status_code == 409
        assert client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200


def test_create_face_generates_id(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        from tests._util import face_payload
        payload = face_payload(tmp_path, fid="ignored", n_supports=172)
        payload.pop("id")
        payload["recognizer"]["state"] = "var/faces/pending/recognizer_state.json"
        payload["source"]["tag"] = "opcua"
        res = client.post("/api/v1/faces", json=payload)
        assert res.status_code == 200, res.text
        generated = res.json()["id"]
        assert generated.startswith("face-")
        assert client.get(f"/api/v1/faces/{generated}").status_code == 200


def test_reset_keeps_config_and_deletes_workspace(tmp_path):
    client, cfg = _client(tmp_path)
    with client:
        workspace = cfg.workspaces_dir / "40109"
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "dummy.txt").write_text("x", encoding="utf-8")
        res = client.post("/api/v1/faces/40109/reset", json={"confirm": "40109"})
        assert res.status_code == 200, res.text
        assert not workspace.exists()
        assert client.get("/api/v1/faces/40109").status_code == 200


def test_delete_face_removes_config(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        res = client.delete("/api/v1/faces/40109?confirm=40109&delete_data=false")
        assert res.status_code == 200, res.text
        assert client.get("/api/v1/faces/40109").status_code == 404
        assert client.get("/api/v1/faces").json() == []


def test_system_config_update_requires_restart(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        data = client.get("/api/v1/system/config").json()
        app = data["sections"]["app"]
        res = client.put("/api/v1/system/config/app",
                         json={"data": {**app["data"], "opc_mode": "active"}, "revision": app["revision"]})
        assert res.status_code == 200, res.text
        assert res.json()["restart_required"] is True
        assert client.get("/api/v1/healthz").json()["restart_required"] is True


def test_opc_test_reports_bad_source_without_saving(tmp_path):
    client, cfg = _client(tmp_path)
    with client:
        source = dict(cfg.store.get_face("40109")["source"])
        source["node_id_mode"] = "browse"
        res = client.post("/api/v1/opc/test", json=source)
        assert res.status_code == 200
        assert res.json()["ok"] is False
        assert "node_id_mode" in res.json()["error"]

