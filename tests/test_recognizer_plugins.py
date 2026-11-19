"""识别器插件化：目录扫描、逐刀快照判刀、重启去重、版本目录迁移、不可训练拒绝。"""
from __future__ import annotations

import json
import textwrap

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from tests._util import face_payload, load_test_config
from yyzj.ingest.opcua import loop
from yyzj.ingest.recognizer import plugins, registry
from yyzj.server.app import create_app

SNAPSHOT = "40109-20261108"
MOCK_SNAPSHOT = "40086-20261108"
PRESSURE = "40108-20261108"


# ---------- 扫描与注册 ----------

def test_scan_finds_shipped_recognizers():
    specs = plugins.scan()
    assert {SNAPSHOT, MOCK_SNAPSHOT, PRESSURE} <= set(specs)
    assert specs[PRESSURE].trainable and specs[PRESSURE].has_model
    for rec_id in (SNAPSHOT, MOCK_SNAPSHOT):
        assert not specs[rec_id].trainable and not specs[rec_id].has_model
    assert plugins.DEFAULT_ID == PRESSURE


def test_unknown_recognizer_is_reported():
    with pytest.raises(plugins.UnknownRecognizer) as exc:
        plugins.get("no-such-20200101")
    assert "no-such-20200101" in str(exc.value)


def test_broken_recognizer_dir_is_skipped(tmp_path, monkeypatch):
    """某个目录导入失败只告警并跳过，不影响其他识别器。"""
    import recognizers

    good = tmp_path / "good-20270101"
    bad = tmp_path / "bad-20270101"
    for d in (good, bad):
        d.mkdir()
        (d / "__init__.py").write_text("", encoding="utf-8")
    (good / "plugin.py").write_text(textwrap.dedent('''
        SPEC = {"title": "测试识别器"}
        def create_service(cfg, **kw):
            return None
    '''), encoding="utf-8")
    (bad / "plugin.py").write_text("raise RuntimeError('坏了')\n", encoding="utf-8")
    monkeypatch.setattr(plugins, "RECOGNIZERS_DIR", tmp_path)
    monkeypatch.setattr(recognizers, "__path__", [*recognizers.__path__, str(tmp_path)])
    try:
        found = plugins.rescan()
        assert "good-20270101" in found and "bad-20270101" not in found
        assert "坏了" in plugins.load_errors()["bad-20270101"]
        assert plugins.listing()[0]["id"] == "good-20270101"
    finally:
        monkeypatch.undo()
        plugins.rescan()
    assert PRESSURE in plugins.scan()


def test_trainer_refuses_non_trainable():
    for rec_id in (SNAPSHOT, MOCK_SNAPSHOT):
        with pytest.raises(plugins.NotTrainable):
            plugins.trainer(rec_id)
    assert plugins.trainer(PRESSURE).train_recognizer


# ---------- 模型解析 ----------

def test_snapshot_recognizer_has_no_model(tmp_path):
    for rec_id in (SNAPSHOT, MOCK_SNAPSHOT):
        cfg = load_test_config(tmp_path / rec_id, recognizer_id=rec_id)
        path, meta, source = registry.resolve_model(cfg, None)
        assert path is None and source == "none"
        info = registry.describe(cfg, None)
        assert info["recognizer"] == rec_id and info["trainable"] is False
        assert info["ready"] is True and info["warning"] == ""


def test_legacy_face_versions_are_migrated_under_builtin_recognizer(tmp_path):
    cfg = load_test_config(tmp_path)
    old = cfg.models_dir / "recognizer" / "v0003"
    old.mkdir(parents=True)
    (old / "model.joblib").write_bytes(b"x")
    (old / "meta.json").write_text(json.dumps({"face": "40109"}), encoding="utf-8")
    registry._migrated.discard(str(cfg.models_dir / "recognizer"))
    versions = registry.list_versions(cfg)
    assert [v["version"] for v in versions] == ["v0003"]
    assert not old.exists()
    moved = cfg.models_dir / "recognizer" / PRESSURE / "v0003"
    assert (moved / "model.joblib").is_file()
    assert json.loads((moved / "meta.json").read_text(encoding="utf-8"))["recognizer"] == PRESSURE


def test_model_of_another_recognizer_is_rejected(tmp_path):
    cfg = load_test_config(tmp_path)
    version = registry.version_dir(cfg, "v0001")
    version.mkdir(parents=True)
    (version / "model.joblib").write_bytes(b"x")
    (version / "meta.json").write_text(json.dumps({"recognizer": "other-20250101"}),
                                       encoding="utf-8")
    from yyzj.storage.db import Db
    db = Db(cfg.db_path)
    db.set_recognizer_active("v0001")
    with pytest.raises(ValueError, match="拒绝加载"):
        registry.resolve_model(cfg, db)


def test_active_version_is_per_recognizer(tmp_path):
    from yyzj.storage.db import Db
    db = Db(tmp_path / "f.db")
    registry.set_active_version(db, PRESSURE, "v0001")
    registry.set_active_version(db, SNAPSHOT, "v0009")
    assert registry.active_version(db, PRESSURE) == "v0001"
    assert registry.active_version(db, SNAPSHOT) == "v0009"


# ---------- 逐刀快照判刀 ----------

def _frame(values, t="2026-11-18 10:00:00", source_times=None):
    """source_times：每个支架的源时间；默认不带（源时间未知，走两帧去抖）。"""
    stamps = source_times or [None] * len(values)
    return pd.DataFrame([
        {"采集时间": t, "轮次": 1, "支架编号": i + 1, "左前立柱压力": v, "右前立柱压力": v,
         "异常": "", "源时间": stamps[i]}
        for i, v in enumerate(values)])


def _snapshot_service(tmp_path, n=4):
    cfg = load_test_config(tmp_path, n_supports=n, recognizer_id=SNAPSHOT)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0
    svc = plugins.of_cfg(cfg).load_plugin().create_service(
        cfg, model_path=None, state_file=cfg.path(cfg.recognizer.state))
    return cfg, svc


A, B, C = [20.0, 21.0, 22.0, 23.0], [20.0, 25.0, 22.0, 23.0], [30.0, 31.0, 32.0, 33.0]


def test_snapshot_needs_two_identical_frames_to_count_a_cut(tmp_path):
    _, svc = _snapshot_service(tmp_path)
    svc.ingest(_frame([0, 0, 0, 0]))            # 未开始发数：无效帧
    svc.ingest(_frame(A, "2026-11-18 10:00:01"))
    assert svc.take_new_events() == []          # 只出现一次，先当候选
    svc.ingest(_frame(A, "2026-11-18 10:00:02"))
    events = svc.take_new_events()
    assert len(events) == 1
    ev = events[0]
    assert ev["相对刀数"] == 1 and ev["推进距离_m"] == 0.865
    assert ev["进刀时间"] == "2026-11-18 10:00:01"      # 取稳定帧第一次出现的时刻
    assert ev["left"] == A and ev["right"] == A


def test_snapshot_ignores_repeats_and_half_written_frames(tmp_path):
    _, svc = _snapshot_service(tmp_path)
    for t in ("01", "02"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    svc.take_new_events()
    # 同一刀重复读到：不重复计刀
    for t in ("03", "04", "05"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    assert svc.take_new_events() == []
    # 读到写了一半的混合帧（只出现一次）再回到旧值：不计刀
    svc.ingest(_frame(B, "2026-11-18 10:00:06"))
    svc.ingest(_frame(A, "2026-11-18 10:00:07"))
    assert svc.take_new_events() == []
    # 真正的新刀：新值连续两帧
    svc.ingest(_frame(C, "2026-11-18 10:00:10"))
    svc.ingest(_frame(C, "2026-11-18 10:00:11"))
    events = svc.take_new_events()
    assert [e["相对刀数"] for e in events] == [2]
    assert events[0]["推进距离_m"] == pytest.approx(0.865 * 2)


def test_snapshot_atomic_frame_counts_cut_immediately(tmp_path):
    """整帧源时间一致（mock 一次性写完）：当轮确认，刀号不比曲线晚一个采集周期。"""
    _, svc = _snapshot_service(tmp_path)
    svc.ingest(_frame(A, "2026-11-18 10:00:01", ["2026-11-18 09:59:58"] * 4))
    events = svc.take_new_events()
    assert [e["相对刀数"] for e in events] == [1]
    assert events[0]["进刀时间"] == "2026-11-18 10:00:01"
    assert svc.numbering_snapshot()["next_cut_no"] == 2
    # 同一帧再读到：不重复计刀
    svc.ingest(_frame(A, "2026-11-18 10:00:06", ["2026-11-18 09:59:58"] * 4))
    assert svc.take_new_events() == []


def test_snapshot_mixed_source_times_still_need_two_frames(tmp_path):
    """源时间不一致（可能是写到一半的混合帧）：仍按两帧去抖。"""
    _, svc = _snapshot_service(tmp_path)
    mixed = ["2026-11-18 10:00:00"] * 2 + ["2026-11-18 09:59:30"] * 2
    svc.ingest(_frame(A, "2026-11-18 10:00:01", mixed))
    assert svc.take_new_events() == []
    svc.ingest(_frame(A, "2026-11-18 10:00:06", mixed))
    assert [e["相对刀数"] for e in svc.take_new_events()] == [1]


def test_snapshot_skips_frames_with_too_few_valid_supports(tmp_path):
    _, svc = _snapshot_service(tmp_path)
    for t in ("01", "02", "03"):
        svc.ingest(_frame([20.0, 0, 0, 0], f"2026-11-18 10:00:{t}"))  # 只有 1/4 有效
    assert svc.take_new_events() == []
    assert svc.st.get("snapshot_last") is None


def test_snapshot_restart_does_not_recount_last_cut(tmp_path):
    cfg, svc = _snapshot_service(tmp_path)
    for t in ("01", "02"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    assert len(svc.take_new_events()) == 1
    # 重启：同一份 state 重新加载，第一帧仍是同一刀 → 不重复
    again = plugins.of_cfg(cfg).load_plugin().create_service(
        cfg, model_path=None, state_file=cfg.path(cfg.recognizer.state))
    for t in ("03", "04"):
        again.ingest(_frame(A, f"2026-11-18 10:01:{t}"))
    assert again.take_new_events() == []


def test_snapshot_seed_from_database_when_state_is_lost(tmp_path):
    """state 丢了：用库里最后一刀的压力补上，避免把最后一刀当新刀。"""
    _, svc = _snapshot_service(tmp_path)
    assert svc.seed(A) is True
    for t in ("01", "02", "03"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    assert svc.take_new_events() == []
    assert svc.seed(B) is False          # 已有上一刀快照时不覆盖


def test_snapshot_numbering_follows_anchor(tmp_path):
    """编号由平台层 CutTracker 负责：锚点生效后，快照识别器接着锚点编号。"""
    _, svc = _snapshot_service(tmp_path)
    svc.set_anchor(401, 346.865)
    for t in ("01", "02"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    ev = svc.take_new_events()[0]
    assert ev["相对刀数"] == 401 and ev["推进距离_m"] == pytest.approx(346.865)
    assert svc.numbering_snapshot()["next_cut_no"] == 402


# ---------- 平台装配 ----------

def test_make_recognizer_builds_the_configured_plugin(tmp_path):
    cfg = load_test_config(tmp_path, recognizer_id=SNAPSHOT)
    assert type(loop.make_recognizer(cfg, True, None, None)).__name__ == "SnapshotService"
    cfg2 = load_test_config(tmp_path / "b", recognizer_id=PRESSURE)
    assert type(loop.make_recognizer(cfg2, True, None, None)).__name__ == "PressureActivityService"


def test_make_recognizer_seeds_snapshot_from_last_cut_in_database(tmp_path):
    from yyzj.storage.db import Db
    cfg = load_test_config(tmp_path, n_supports=4, recognizer_id=SNAPSHOT)
    db = Db(cfg.db_path)
    db.insert_cut(cfg.face.id, 400, 346.0, "2026-11-18 09:00:00", A, "history",
                  "auto_approved", {})
    svc = loop.make_recognizer(cfg, True, None, db)
    for t in ("01", "02", "03"):
        svc.ingest(_frame(A, f"2026-11-18 10:00:{t}"))
    assert svc.take_new_events() == []


def test_make_recognizer_missing_plugin_reports_clearly(tmp_path):
    cfg = load_test_config(tmp_path)
    cfg.recognizer.id = "gone-20200101"
    with pytest.raises(plugins.UnknownRecognizer) as exc:
        loop.make_recognizer(cfg, True, None, None)
    assert "gone-20200101" in str(exc.value)


# ---------- API ----------

def _client(tmp_path, recognizer_id):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172, recognizer_id=recognizer_id)
    return TestClient(create_app(cfg, background=False, store=cfg.store)), cfg


def test_recognizers_listing_api(tmp_path):
    client, _ = _client(tmp_path, SNAPSHOT)
    with client:
        data = client.get("/api/v1/recognizers").json()
        assert data["default"] == PRESSURE
        assert {SNAPSHOT, MOCK_SNAPSHOT, PRESSURE} <= {item["id"] for item in data["items"]}


def test_non_trainable_recognizer_rejects_training(tmp_path):
    client, _ = _client(tmp_path, SNAPSHOT)
    with client:
        status = client.get("/api/v1/faces/40109/recognizer").json()
        assert status["trainable"] is False and status["versions"] == []
        res = client.post("/api/v1/faces/40109/recognizer/train", json={"force": True})
        assert res.status_code == 422, res.text
        assert "不需要" in res.text
        assert client.post("/api/v1/faces/40109/recognizer/v0001/activate").status_code == 422


def test_trainable_recognizer_accepts_training(tmp_path):
    client, _ = _client(tmp_path, PRESSURE)
    with client:
        status = client.get("/api/v1/faces/40109/recognizer").json()
        assert status["trainable"] is True
        res = client.post("/api/v1/faces/40109/recognizer/train", json={"force": False})
        assert res.status_code == 200, res.text


def test_create_face_defaults_to_builtin_recognizer_and_validates_id(tmp_path):
    client, _ = _client(tmp_path, SNAPSHOT)
    with client:
        payload = face_payload(tmp_path, fid="newface", n_supports=172)
        payload["recognizer"].pop("id", None)
        payload["source"]["tag"] = "opcua"
        assert client.post("/api/v1/faces", json=payload).status_code == 200
        assert client.get("/api/v1/faces/newface").json()["profile"]["recognizer"]["id"] == PRESSURE

        bad = face_payload(tmp_path, fid="badface", n_supports=172, recognizer_id="nope-20200101")
        bad["source"]["tag"] = "opcua"
        res = client.post("/api/v1/faces", json=bad)
        assert res.status_code == 422 and "recognizer.id" in res.text


def test_update_without_recognizer_id_keeps_existing_one(tmp_path):
    """旧前端更新时不带 id：不能悄悄把 40109 面改回默认识别器。"""
    client, _ = _client(tmp_path, SNAPSHOT)
    with client:
        face = client.get("/api/v1/faces/40109").json()["profile"]
        face["recognizer"].pop("id", None)
        res = client.put("/api/v1/faces/40109", json=face)
        assert res.status_code == 200, res.text
        assert client.get("/api/v1/faces/40109").json()["profile"]["recognizer"]["id"] == SNAPSHOT


def test_changing_recognizer_resets_state_with_backup(tmp_path):
    client, cfg = _client(tmp_path, PRESSURE)
    with client:
        state = cfg.path(cfg.recognizer.state)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{"events": []}', encoding="utf-8")
        face = client.get("/api/v1/faces/40109").json()["profile"]
        face["recognizer"]["id"] = SNAPSHOT
        res = client.put("/api/v1/faces/40109", json=face)
        assert res.status_code == 200, res.text
        assert not state.exists()
        assert list(state.parent.glob("recognizer_state.*.bak"))
        assert client.get("/api/v1/faces/40109").json()["profile"]["recognizer"]["id"] == SNAPSHOT


# ---------- 端到端：mock 逐刀回放 → OPC 读取 → 快照识别器 ----------

def test_mock_replay_to_snapshot_recognizer_counts_every_cut_exactly_once(tmp_path):
    """真实起一个 mock OPC 服务：4 刀回放，读取端按 0.15s 轮询，必须恰好识别出 4 刀，值与原表一致。"""
    import asyncio
    import socket

    from tests.test_opcua_mock import _history, _wait_server
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import OpcUaReader

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    cfg = load_test_config(tmp_path, fid="e2e", n_supports=3, recognizer_id=SNAPSHOT)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0
    cfg.source.url = f"opc.tcp://127.0.0.1:{port}"
    history = _history(tmp_path / "replay.xlsx", n=3, cuts=4)
    svc = loop.make_recognizer(cfg, True, None, None)

    async def scenario():
        task = asyncio.create_task(serve(cfg, port, data=str(history), start_cut=1, hold_seconds=0.8))
        events = []
        try:
            await _wait_server(port)
            reader = OpcUaReader(cfg.source)
            await reader.connect()
            for _ in range(60):          # 4 刀 × 0.8s ≈ 3.2s，轮询约 9s 足够
                try:
                    rows = await reader.read_rows()
                except ConnectionError:
                    break                # 数据回放完毕，mock 已按设计停止
                svc.ingest(pd.DataFrame(rows), False)
                events += svc.take_new_events()
                await asyncio.sleep(0.15)
            await reader.close()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        return events

    events = asyncio.run(scenario())
    assert [e["相对刀数"] for e in events] == [1, 2, 3, 4]
    for cut, ev in enumerate(events, start=1):
        assert ev["left"] == [30.0 + cut + i for i in range(3)]
