"""多工作面 profile、按 face API、历史逐刀表。"""
import json
import pathlib

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from yyzj.config import load_config
from yyzj.core.data import load_history
from yyzj.server.app import create_app


def _load(faces_dir):
    """测试工作区放到临时目录，避免写到仓库的 var/faces。"""
    return load_config(faces_dir=faces_dir,
                       overrides={"paths": {"workspaces_dir": str(pathlib.Path(faces_dir) / "_var")}})


def _profile(path, fid, n, history="datas/x.xlsx", **extra):
    text = f'''
id = "{fid}"
name = "Face {fid}"
n_supports = {n}
step_m = 1.0
history_xlsx = "{history}"
algorithms = ["RF_LSTM"]
{extra.get("body", "")}
[source]
type = "opcua"
url = "opc.tcp://127.0.0.1:1"
index_start = 1
index_end = {n}
points = ["左前立柱压力", "右前立柱压力"]
tag = "mock"
[recognizer]
model = "models/activity/alz/pressure_activity_model.joblib"
state = "var/faces/{fid}/recognizer_state.json"
'''
    path.write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def faces_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("faces")
    _profile(d / "a.toml", "a", 4)
    _profile(d / "b.toml", "b", 6)
    return d


def test_profiles_are_discovered_and_isolated(faces_dir):
    cfg = _load(faces_dir)
    assert cfg.face_ids == ["a", "b"]
    assert cfg.app.default_face == "a"
    a, b = cfg.for_face("a"), cfg.for_face("b")
    assert (a.face.n_supports, b.face.n_supports) == (4, 6)
    assert a.var_dir != b.var_dir
    assert a.var_dir.name == "a" and b.var_dir.name == "b"


def test_face_api_and_websocket(faces_dir):
    cfg = _load(faces_dir)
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


def test_activate_face_updates_default(faces_dir):
    cfg = _load(faces_dir)
    app = create_app(cfg, background=False)
    with TestClient(app) as client:
        r = client.post("/api/v1/faces/activate?face=b")
        assert r.status_code == 200 and r.json()["face"] == "b"
        assert client.get("/api/v1/status").json()["face_id"] == "b"
        assert client.post("/api/v1/faces/activate?face=nope").status_code == 404


def test_invalid_opc_mode_rejected(faces_dir):
    with pytest.raises(ValueError):
        load_config(faces_dir=faces_dir, overrides={"app": {"opc_mode": "bad"}})


def test_history_accepts_single_header_row(tmp_path):
    path = tmp_path / "history.xlsx"
    pd.DataFrame([
        ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#"],
        [1, 1.0, "2026-11-12 18:00:00", 30.0, 31.0],
        [2, 2.0, "2026-11-12 18:05:00", 32.0, 33.0],
    ]).to_excel(path, header=False, index=False)
    _profile(tmp_path / "h.toml", "h", 2, history=path.as_posix())
    cfg = _load(tmp_path).for_face("h")
    tb = load_history(cfg)
    assert list(tb.cut_no) == [1, 2]
    assert tb.values.shape == (2, 2)
