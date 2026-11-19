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


# ---------- P2-5 新版本上线前冒烟，失败不切换 ----------

def _corrupt_copy(cfg, db, version):
    """复制一个版本并把权重写坏：文件齐全、meta 正常，只有真正加载时才暴露问题。"""
    import shutil
    src = cfg.models_dir / db.active_version(cfg.face.id, "RF_LSTM")["version"]
    dst = cfg.models_dir / version
    shutil.copytree(src, dst)
    (dst / "rf.joblib").write_bytes(b"not a model")
    db.add_version(version, cfg.face.id, "archived", "finetune", 1, 2, False, {})
    return dst


def _cleanup(cfg, db, version):
    import shutil
    db.delete_versions([version])
    shutil.rmtree(cfg.models_dir / version, ignore_errors=True)


def test_smoke_check_passes_for_healthy_and_fails_for_broken(cfg, bootstrapped):
    import pytest
    from yyzj.core.algorithms import smoke_check
    db = bootstrapped
    active = db.active_version(cfg.face.id, "RF_LSTM")["version"]
    smoke_check(cfg, db, "RF_LSTM", active)                      # 健康版本：不抛异常

    broken = _corrupt_copy(cfg, db, "v9100").name
    try:
        with pytest.raises(RuntimeError, match="冒烟预测失败"):
            smoke_check(cfg, db, "RF_LSTM", broken)
        with pytest.raises(RuntimeError, match="版本包校验失败"):
            smoke_check(cfg, db, "RF_LSTM", "v9999")             # 不存在的版本
    finally:
        _cleanup(cfg, db, broken)


def test_manual_activate_rejects_broken_version_and_keeps_old(cfg, bootstrapped):
    from fastapi.testclient import TestClient
    from yyzj.server.app import create_app
    db = bootstrapped
    before = db.active_version(cfg.face.id, "RF_LSTM")["version"]
    broken = _corrupt_copy(cfg, db, "v9101").name
    try:
        with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
            res = client.post(f"/api/v1/models/{broken}/activate")
            assert res.status_code == 422 and "冒烟失败" in res.json()["detail"]
            assert db.active_version(cfg.face.id, "RF_LSTM")["version"] == before     # 旧版本继续服务
    finally:
        _cleanup(cfg, db, broken)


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


# ---------- P2-11 删除/重置前必须能安全停止采集 ----------

def _opc_tasks(face_ids):
    import asyncio
    from types import SimpleNamespace
    from yyzj.server.opc_tasks import OpcTasks

    rts = {fid: SimpleNamespace(ingest_lock=asyncio.Lock(), startup_event=None, cfg=None,
                                opc_update=lambda **kw: None) for fid in face_ids}
    registry = SimpleNamespace(get=lambda fid: rts[fid])

    async def forever(rt, registry, hub, publish, run):
        await asyncio.sleep(3600)

    tasks = OpcTasks(registry, None, None, None, loop_fn=forever)
    tasks.stop_timeout = 0.1
    return tasks, rts


def test_strict_stop_refuses_while_ingest_is_running():
    import asyncio
    import pytest
    from yyzj.server.opc_tasks import OpcBusy

    async def scenario():
        tasks, rts = _opc_tasks(["f"])
        await tasks.start("f")
        await rts["f"].ingest_lock.acquire()               # 采集线程正在写 state
        with pytest.raises(OpcBusy):
            await tasks.stop("f", strict=True)
        assert tasks.is_running("f")                       # 原状不变：任务仍在运行，没有被硬取消
        await tasks.stop("f")                              # 非严格模式保持旧行为（超时后仍取消）
        assert not tasks.is_running("f")
        rts["f"].ingest_lock.release()

        await tasks.start("f")
        await tasks.stop("f", strict=True)                 # 空闲时严格停止正常完成
        assert not tasks.is_running("f")

    asyncio.run(scenario())


def test_strict_stop_all_restores_already_stopped_faces():
    import asyncio
    import pytest
    from yyzj.server.opc_tasks import OpcBusy

    async def scenario():
        tasks, rts = _opc_tasks(["a", "b"])
        await tasks.start_all(["a", "b"])
        await rts["b"].ingest_lock.acquire()
        with pytest.raises(OpcBusy):
            await tasks.stop_all(strict=True)
        assert tasks.is_running("a") and tasks.is_running("b")      # 先停掉的 a 被重新拉起
        rts["b"].ingest_lock.release()
        await tasks.stop_all()

    asyncio.run(scenario())


def test_delete_face_keeps_everything_when_data_dir_is_locked(tmp_path, monkeypatch):
    import shutil
    from fastapi.testclient import TestClient
    from yyzj.server.app import create_app
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        workspace = cfg.workspaces_dir / "40109"
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "dummy.txt").write_text("x", encoding="utf-8")

        def locked(*args, **kwargs):
            raise PermissionError("文件被占用")

        monkeypatch.setattr(shutil, "rmtree", locked)
        res = client.delete("/api/v1/faces/40109?confirm=40109&delete_data=true")
        assert res.status_code == 409 and "删除数据目录失败" in res.json()["detail"]
        assert client.get("/api/v1/faces/40109").status_code == 200       # 面还在，可以重试
        assert (workspace / "dummy.txt").exists()
        monkeypatch.undo()
        assert client.delete("/api/v1/faces/40109?confirm=40109&delete_data=true").status_code == 200
        assert not workspace.exists()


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

def test_portable_path_and_state_normalization(tmp_path):
    from pathlib import Path
    from yyzj.config import normalize_state_path, portable_path
    base = tmp_path / "proj"
    ws = base / "var" / "faces"
    (ws / "f1").mkdir(parents=True)

    assert portable_path(ws / "f1" / "s.json", base) == "var/faces/f1/s.json"      # 项目内：相对路径、正斜杠
    outside = tmp_path / "elsewhere" / "s.json"
    assert portable_path(outside, base) == str(outside)                              # 项目外：保持绝对
    assert portable_path("var/faces/f1/s.json", base) == "var/faces/f1/s.json"

    # 旧库里的绝对路径指向拷贝前的位置：文件名和工作面目录对得上 → 改用当前工作区下的默认位置
    stale = tmp_path / "old_machine" / "proj" / "var" / "faces" / "f1" / "recognizer_state.json"
    assert normalize_state_path(str(stale), "f1", ws, base) == "var/faces/f1/recognizer_state.json"
    # 已在当前工作区内的绝对路径：只是改成相对写法，指向不变
    inside = ws / "f1" / "recognizer_state.json"
    assert normalize_state_path(str(inside), "f1", ws, base) == "var/faces/f1/recognizer_state.json"
    # 用户明确配置的其他路径不动
    custom = tmp_path / "custom" / "my_state.json"
    assert normalize_state_path(str(custom), "f1", ws, base) == str(custom)
    assert normalize_state_path("", "f1", ws, base) == ""


def test_load_config_rebases_stale_absolute_state(tmp_path):
    from yyzj.config import load_config
    from yyzj.config_store import ConfigStore
    store = ConfigStore(tmp_path / "config" / "yyzj.db")
    payload = face_payload(tmp_path, fid="40109")
    payload["recognizer"] = dict(payload["recognizer"])
    payload["recognizer"]["state"] = str(tmp_path / "old_machine" / "var" / "faces" / "40109" / "recognizer_state.json")
    store.create_face(payload)
    cfg = load_config(store=store, overrides={"base_dir": tmp_path,
                                              "paths": {"workspaces_dir": str(tmp_path / "var" / "faces")}})
    state = cfg.faces["40109"].recognizer.state
    assert state == "var/faces/40109/recognizer_state.json"
    assert cfg.path(state) == tmp_path / "var" / "faces" / "40109" / "recognizer_state.json"
    # 库里的原值没有被改写（只在读取时规范化）
    from yyzj.server.profiles import diff_profiles, profile_from_payload, with_normalized_state
    raw = profile_from_payload(store.get_face("40109"))
    assert raw.recognizer.state != state
    # 详情/更新两侧都规范化后，旧库工作面保存时不会把 state 的两种写法当成“被修改”
    impact = diff_profiles(with_normalized_state(raw, cfg), cfg.faces["40109"])
    changed = impact["blocked"] + impact["restart_required"] + impact["hot"] + impact["display"]
    assert "recognizer.state" not in changed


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


def test_legacy_absolute_state_face_can_still_be_saved(tmp_path):
    """旧库里存着绝对路径的工作面：详情返回规范化后的路径，原样保存不会被当成修改 state。"""
    from fastapi.testclient import TestClient
    from yyzj.config_store import ConfigStore
    from yyzj.config import load_config
    from yyzj.server.app import create_app
    store = ConfigStore(tmp_path / "config" / "yyzj.db")
    payload = face_payload(tmp_path, fid="40109")
    payload["recognizer"] = dict(payload["recognizer"])
    payload["recognizer"]["state"] = str(tmp_path / "old_machine" / "var" / "faces" / "40109" / "recognizer_state.json")
    store.create_face(payload)
    cfg = load_config(store=store, overrides={"base_dir": tmp_path,
                                              "paths": {"workspaces_dir": str(tmp_path / "var" / "faces"),
                                                        "var_dir": str(tmp_path / "var" / "faces" / "40109")}})
    with TestClient(create_app(cfg, background=False, store=store)) as client:
        detail = client.get("/api/v1/faces/40109").json()
        assert detail["profile"]["recognizer"]["state"] == "var/faces/40109/recognizer_state.json"
        body = dict(detail["profile"])
        body["name"] = "renamed"
        body["revision"] = detail["revision"]
        res = client.put("/api/v1/faces/40109", json=body)
        assert res.status_code == 200, res.text
