"""多工作面 profile、按 face API、xlsx 数据源。"""
import json
import pathlib

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from yyzj.config import load_config
from yyzj.core.data import load_history
from yyzj.ingest.sources import XlsxPollingSource
from yyzj.server.app import create_app


def _load(faces_dir):
    """测试工作区放到临时目录，避免写到仓库的 var/faces。"""
    return load_config(faces_dir=faces_dir,
                       overrides={"paths": {"workspaces_dir": str(pathlib.Path(faces_dir) / "_var")}})


def _profile(path, fid, n, source, **extra):
    text = f'''
id = "{fid}"
name = "Face {fid}"
n_supports = {n}
step_m = 1.0
history_xlsx = "datas/x.xlsx"
algorithms = ["RF_LSTM"]
{extra.get("body", "")}
[source]
{source}
'''
    path.write_text(text, encoding="utf-8")


@pytest.fixture(scope="module")
def faces_dir(tmp_path_factory):
    d = tmp_path_factory.mktemp("faces")
    _profile(d / "a.toml", "a", 4, 'type = "xlsx"\npath = "runtime/a/x.xlsx"')
    _profile(d / "b.toml", "b", 6, 'type = "xlsx"\npath = "runtime/b/x.xlsx"')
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


def test_xlsx_source_reads_new_standard_rows(tmp_path):
    path = tmp_path / "cut.xlsx"
    rows = [
        ["标准逐刀表"],
        ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#"],
        [1, 1.0, "2026-11-12 18:00:00", 30.0, 31.0],
        [2, 2.0, "2026-11-12 18:05:00", 32.0, None],
    ]
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    profile = tmp_path / "x.toml"
    profile.write_text(f'''
id = "x"
n_supports = 2
step_m = 1.0
history_xlsx = "{path.as_posix()}"
[source]
type = "xlsx"
path = "{path.as_posix()}"
''', encoding="utf-8")
    cfg = _load(tmp_path).for_face("x")
    src = XlsxPollingSource(cfg)
    got = src.fetch(0)
    assert [r["cut_no"] for r in got] == [1, 2]
    assert got[1]["values"] == [32.0, None]
    assert src.fetch(1)[0]["cut_no"] == 2


def test_history_accepts_single_header_row(tmp_path):
    path = tmp_path / "history.xlsx"
    pd.DataFrame([
        ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#"],
        [1, 1.0, "2026-11-12 18:00:00", 30.0, 31.0],
        [2, 2.0, "2026-11-12 18:05:00", 32.0, 33.0],
    ]).to_excel(path, header=False, index=False)
    profile = tmp_path / "h.toml"
    profile.write_text(f'''
id = "h"
n_supports = 2
step_m = 1.0
history_xlsx = "{path.as_posix()}"
[source]
type = "xlsx"
path = "{path.as_posix()}"
''', encoding="utf-8")
    cfg = _load(tmp_path).for_face("h")
    tb = load_history(cfg)
    assert list(tb.cut_no) == [1, 2]
    assert tb.values.shape == (2, 2)
