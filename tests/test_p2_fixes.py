"""评估 P2 修复：演示等待期间时钟、算法顺序误报重启、新版本上线冒烟与回滚。"""
import sqlite3
from datetime import datetime

from tests._util import face_payload, load_test_config
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.server.profiles import diff_profiles, profile_from_payload


# ---------- P2-17 mock 等待开始指令期间，演示业务时钟不前进 ----------

def test_demo_clock_does_not_advance_while_waiting(tmp_path):
    cfg = load_test_config(tmp_path, fid="w", n_supports=2)
    reader = OpcUaReader(cfg.source)
    start = datetime(2025, 12, 18, 6, 50, 0)
    reader.configure_demo(start, 750.0, "ns=2;s=demo/cut_index")

    waits = {reader._next_stamp(frozen=True) for _ in range(20)}
    assert waits == {"2025-12-18 06:50:00"}            # 等多久都停在起点，不因等待拉长与历史末刀的间隔
    assert reader._next_stamp() == "2025-12-18 06:50:00"      # 开始后第一读仍是起点
    assert reader._next_stamp() == "2025-12-18 07:02:30"      # 之后每读一次前进 750 s
    assert reader._next_stamp() == "2025-12-18 07:15:00"


# ---------- P2-16 启用算法的顺序不同不算配置变化 ----------

def test_algorithm_order_does_not_require_restart(tmp_path):
    algs = ["RF_LSTM", "LightGBM", "PB_HGB", "PINN"]
    a = profile_from_payload(face_payload(tmp_path, algorithms=algs))
    b = profile_from_payload(face_payload(tmp_path, algorithms=list(reversed(algs))))
    diff = diff_profiles(a, b)
    assert diff["restart_required"] == [] and diff["blocked"] == [] and "algorithms" not in diff["display"]

    c = profile_from_payload(face_payload(tmp_path, algorithms=algs[:3]))
    assert "algorithms" in diff_profiles(a, c)["restart_required"]        # 真正增减算法仍要重启


# ---------- P2-4 目标刀口径统一；跨缺口预测不参与评分 ----------

def test_target_cut_is_the_larger_of_next_cut_and_numbering(tmp_path):
    from yyzj.server.service import Service
    from yyzj.storage.db import Db
    cfg = load_test_config(tmp_path, n_supports=2)
    svc = Service(cfg, Db(cfg.db_path))
    assert svc.target_cut_for(900, {"next_cut_no": None}) == 901
    assert svc.target_cut_for(900, {"next_cut_no": 401}) == 901          # 编号状态落后于末刀：取末刀 + 1
    assert svc.target_cut_for(900, {"next_cut_no": 951}) == 951          # 跳号标定：编号领先


def test_cross_gap_prediction_is_not_scored(tmp_path):
    """跳号标定后，基准在缺口之前的预测不参与评分，否则缺口里压力的自然变化会被算成模型误差。"""
    from dataclasses import replace
    from yyzj.server.service import Service
    from yyzj.storage.db import Db
    cfg = load_test_config(tmp_path, n_supports=4)
    cfg = replace(cfg, review=replace(cfg.review, sample_rate=0, escalate_on_regression=True, dev_supports=1,
                                      dev_mpa=1.0))
    db = Db(cfg.db_path)
    face = cfg.face.id
    db.insert_cut(face, 1, 1.0, "2026-01-01 01:00:00", [30.0] * 4, "sim", "auto_approved", {})
    db.save_prediction(face, 3, 1, "v0001", [10.0] * 4)                 # 基准第 1 刀、目标第 3 刀：跨缺口
    svc = Service(cfg, db)
    msgs = svc.ingest_cut({"cut_no": 3, "distance_m": 3.0, "cut_time": "2026-01-01 03:00:00",
                           "values": [30.0] * 4}, "sim")
    assert not any(t == "evaluation" for t, _ in msgs)                   # 没有评分消息
    assert db.get_predictions(face, 3)["RF_LSTM"].get("mae") is None      # 预测行未被写入误差
    assert db.get_cut(face, 3)["status"] != "pending"                     # 40 MPa 的“偏差”没有触发风险升级


def test_predict_endpoint_reports_same_target_as_dashboard(cfg, bootstrapped):
    from fastapi.testclient import TestClient
    from yyzj.server.app import create_app
    db, face = bootstrapped, cfg.face.id
    base = db.max_cut(face)
    orig = db.get_numbering(face)
    db.set_numbering(face, next_cut_no=base + 6, next_distance_m=float(base + 6))     # 跳号标定：缺口 5 刀
    try:
        with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
            body = client.post("/api/v1/predict", json={}).json()
            latest = client.get("/api/v1/predict/latest").json()
            assert body["target_cut"] == latest["target_cut"] == base + 6
            assert body["gap_cuts"] == latest["gap_cuts"] == 5
    finally:
        with db.conn() as c:                                              # 还原：set_numbering 不能写回 NULL
            c.execute("UPDATE numbering_state SET next_cut_no=?, next_distance_m=? WHERE face_id=?",
                      (orig["next_cut_no"], orig["next_distance_m"], face))


# ---------- P2-7 读库失败不再静默 ----------

def test_list_faces_logs_read_failures_once(tmp_path, caplog):
    import logging
    from fastapi.testclient import TestClient
    from yyzj.server import profiles
    from yyzj.server.app import create_app
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    profiles._WARNED.clear()
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        rt = client.app.state.registry.get("40109")

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError("database is locked")

        rt.db.max_cut = broken
        with caplog.at_level(logging.WARNING, logger="yyzj.profiles"):
            for _ in range(3):                                           # 页面每 5 秒轮询一次
                assert client.get("/api/v1/faces").status_code == 200
        messages = [r.getMessage() for r in caplog.records if r.name == "yyzj.profiles"]
        assert any("工作面列表读取库内刀数失败" in m for m in messages)       # 不再静默
        assert len(messages) == len(set(messages))                       # 轮询 3 次，每个读取点只记一次，不刷屏
        assert all(r.exc_info for r in caplog.records if r.name == "yyzj.profiles")   # 带堆栈


# ---------- P2-10 导入历史期间采集不能计刀 ----------

def test_history_import_holds_ingest_lock(tmp_path, monkeypatch):
    import pathlib
    from fastapi.testclient import TestClient
    from tests._util import DEFAULT_HISTORY
    from yyzj.server import profiles
    from yyzj.server.app import create_app
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    seen = {}
    real = profiles.import_xlsx

    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        rt = client.app.state.registry.get("40109")

        def spy(*args, **kwargs):
            seen["locked_during_import"] = rt.ingest_lock.locked()      # 导入线程运行时锁必须被持有
            return real(*args, **kwargs)

        monkeypatch.setattr(profiles, "import_xlsx", spy)
        raw = pathlib.Path(DEFAULT_HISTORY).read_bytes()
        res = client.post("/api/v1/faces/40109/history?filename=history.xlsx", content=raw,
                          headers={"Content-Type": "application/octet-stream"})
        assert res.status_code == 200, res.text
        assert seen["locked_during_import"] is True
        assert not rt.ingest_lock.locked()                               # 导入完成后释放
        assert rt.db.max_cut("40109") > 0


# ---------- P2-1 识别 state 路径要能整目录拷贝 ----------

def test_portable_path(tmp_path):
    from yyzj.config import portable_path
    base = tmp_path / "proj"
    ws = base / "var" / "faces"
    (ws / "f1").mkdir(parents=True)

    assert portable_path(ws / "f1" / "s.json", base) == "var/faces/f1/s.json"      # 项目内：相对路径、正斜杠
    outside = tmp_path / "elsewhere" / "s.json"
    assert portable_path(outside, base) == str(outside)                              # 项目外：保持绝对
    assert portable_path("var/faces/f1/s.json", base) == "var/faces/f1/s.json"


def test_create_face_stores_relative_state(tmp_path):
    from fastapi.testclient import TestClient
    from yyzj.server.app import create_app
    cfg = load_test_config(tmp_path, fid="40109", overrides={"base_dir": tmp_path})
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        payload = dict(client.get("/api/v1/faces/40109").json()["profile"])
        payload["id"] = "newface"
        payload["name"] = "new face"
        payload["recognizer"] = dict(payload["recognizer"])
        payload["recognizer"]["state"] = ""                                   # 让服务端生成默认位置
        payload["source"] = dict(payload["source"])
        res = client.post("/api/v1/faces", json=payload)
        assert res.status_code == 200, res.text
        stored = cfg.store.get_face("newface")["recognizer"]["state"]
        assert stored == "var/faces/newface/recognizer_state.json"              # 不再是 D:\...\ 的绝对路径

