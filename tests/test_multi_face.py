"""多工作面、按 face API、历史逐刀表。"""
import json
import pathlib

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from tests._util import face_payload
from yyzj.config import load_config
from yyzj.config_store import ConfigStore
from yyzj.core.data import load_history
from yyzj.server.app import create_app


def _make(base, faces):
    store = ConfigStore(base / "config" / "yyzj.db")
    for fid, n in faces:
        if store.get_face(fid) is None:
            store.create_face(face_payload(base, fid=fid, n_supports=n))
    return load_config(store=store, overrides={
        "paths": {"workspaces_dir": str(base / "var" / "faces")},
    })


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    return tmp_path_factory.mktemp("faces")


def test_faces_are_discovered_and_isolated(base):
    cfg = _make(base, [("a", 4), ("b", 6)])
    assert cfg.face_ids == ["a", "b"]
    assert cfg.app.default_face == "a"
    a, b = cfg.for_face("a"), cfg.for_face("b")
    assert (a.face.n_supports, b.face.n_supports) == (4, 6)
    assert a.var_dir != b.var_dir
    assert a.var_dir.name == "a" and b.var_dir.name == "b"


def test_face_api_and_websocket(base):
    cfg = _make(base, [("a", 4), ("b", 6)])
    app = create_app(cfg, background=False)
    with TestClient(app) as client:
        faces = client.get("/api/v1/faces").json()
        assert [f["id"] for f in faces] == ["a", "b"]
        assert faces[0]["default"] is True
        assert client.get("/api/v1/status?face=a").json()["face_id"] == "a"
        assert client.get("/api/v1/status?face=b").json()["n_supports"] == 6
        assert client.get("/api/v1/status?face=nope").status_code == 404
        with client.websocket_connect("/ws/realtime?face=b") as ws:
            snap = json.loads(ws.receive_text())
            assert snap["data"]["face_id"] == "b"
            assert snap["data"]["n_supports"] == 6


def test_opc_status_api(base):
    cfg = _make(base, [("a", 4)])
    app = create_app(cfg, background=False)
    with TestClient(app) as client:
        data = client.get("/api/v1/opc/status?face=a").json()
        assert data["face_id"] == "a"
        assert data["connected"] is False
        assert data["url"] == "opc.tcp://127.0.0.1:1"
        assert (data["host"], data["port"]) == ("127.0.0.1", 1)
        assert data["device_type"] == "液压支架"
        assert data["device_count"] == 4
        assert data["points"] == ["左前立柱压力", "右前立柱压力"]
        assert (data["point_count"], data["tag_count"]) == (2, 8)
        assert client.get("/api/v1/opc/status?face=nope").status_code == 404


def test_activate_face_updates_default(base):
    cfg = _make(base, [("a", 4), ("b", 6)])
    app = create_app(cfg, background=False)
    with TestClient(app) as client:
        r = client.post("/api/v1/faces/b/activate")
        assert r.status_code == 200 and r.json()["face"] == "b"
        assert client.get("/api/v1/status").json()["face_id"] == "b"
        assert client.post("/api/v1/faces/nope/activate").status_code == 404


def test_invalid_opc_mode_rejected(tmp_path):
    store = ConfigStore(tmp_path / "config" / "yyzj.db")
    with pytest.raises(ValueError):
        load_config(store=store, overrides={"app": {"opc_mode": "bad"}})


def test_history_accepts_single_header_row(tmp_path):
    path = tmp_path / "history.xlsx"
    pd.DataFrame([
        ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#"],
        [1, 1.0, "2026-11-12 18:00:00", 30.0, 31.0],
        [2, 2.0, "2026-11-12 18:05:00", 32.0, 33.0],
    ]).to_excel(path, header=False, index=False)
    cfg = _make(tmp_path, [("h", 2)])
    store = cfg.store
    row = store.get_face("h")
    row["history_xlsx"] = path.as_posix()
    store.update_face("h", row, row["revision"])
    cfg = load_config(store=store, overrides={
        "paths": {"workspaces_dir": str(tmp_path / "var" / "faces")},
    })
    tb = load_history(cfg.for_face("h"))
    assert list(tb.cut_no) == [1, 2]
    assert tb.values.shape == (2, 2)
