"""OPC 数据链路加固：重放、契约、序号、告警持久化、主算法、按面审核阈值。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pandas as pd

from yyzj.config import load_config
from yyzj.config_store import ConfigStore
from yyzj.core.algorithm_spec import validity_report
from yyzj.core.algorithms import primary_algorithm
from yyzj.core import bundle
from yyzj.ingest.opcua import loop as opc_loop
from yyzj.ingest.recognizer import CutService
from yyzj.server.hub import Hub, message
from yyzj.storage.db import Db
from tests._util import DEFAULT_MODEL, load_test_config


def test_validity_report_matches_algorithm_training_masks():
    values = [0, 5, 10, 60, 70, None]
    rf = validity_report(values, "RF_LSTM")
    assert rf["invalid"] == [1, 5, 6]          # 0<5, 70>60, None
    lgb = validity_report(values, "LightGBM")
    assert lgb["invalid"] == [1, 2, 6]         # 0<10, 5<10, None
    pinn = validity_report(values, "PINN")
    assert pinn["invalid"] == [1, 6]           # p<=0, None
    assert rf["valid"] + len(rf["invalid"]) == len(values)


def test_bundle_rejects_recognizer_contract_mismatch(tmp_path):
    cfg = load_test_config(tmp_path)
    version = "v0001"
    d = cfg.models_dir / version
    d.mkdir(parents=True, exist_ok=True)
    for name in bundle.required_files(cfg.models_dir, version):
        (d / name).write_bytes(b"x")
    meta = {
        "algorithm": "RF_LSTM", "face_id": cfg.face.id,
        "n_supports": cfg.face.n_supports,
        "support_spacing_m": cfg.face.support_spacing_m,
        "advance_step_m": cfg.face.step_m, "feature_version": bundle.FEATURE_VERSION,
        "decision_minutes": 5, "pressure_min": 0.0, "pressure_max": 85.0,
        "fill_value": 30.0, "warmup_bins": 36, "bins_window": 80,
    }
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert bundle.validate(cfg.models_dir, version, cfg, "RF_LSTM") == (True, "")
    meta["decision_minutes"] = 10
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    ok, reason = bundle.validate(cfg.models_dir, version, cfg, "RF_LSTM")
    assert not ok and "decision_minutes" in reason


def test_db_cut_nos_and_alert_persistence(tmp_path):
    db = Db(tmp_path / "x.db")
    assert db.insert_cut("f", 423, 1.0, "2026-01-01 00:00:00", [30.0, 31.0],
                         "sim", "auto_approved", {}) is True
    assert db.insert_cut("f", 425, 2.0, "2026-01-01 00:01:00", [30.0, 31.0],
                         "sim", "auto_approved", {}) is True
    assert db.cut_nos("f") == {423, 425}       # 425 在、424 缺，max_cut 不能当水位线
    db.add_event("alert", {"time": "01:00:00", "level": 1, "source": "qc", "msg": "a"})
    db.add_event("alert", {"time": "01:00:01", "level": 2, "source": "qc", "msg": "b"})
    db.add_event("model_updated", {"version": "v1"})
    alerts = db.recent_alerts(2)
    assert [a["msg"] for a in alerts] == ["b", "a"]


def test_cut_service_replays_only_undelivered_missing_events(tmp_path):
    svc = CutService(DEFAULT_MODEL, tmp_path / "state.json", supports=2, advance=0.865,
                     decision_minutes=5, maintenance_enabled=False)
    svc.st["events"] = [
        {"相对刀数": 423, "推进距离_m": 1.0, "进刀时间": "t", "left": [30.0, 31.0]},
        {"相对刀数": 424, "推进距离_m": 2.0, "进刀时间": "t", "left": [30.0, 31.0],
         "delivered": True},
        {"相对刀数": 425, "推进距离_m": 3.0, "进刀时间": "t", "left": [30.0, 31.0]},
        {"相对刀数": 426, "推进距离_m": 4.0, "进刀时间": "t", "left": [30.0, 31.0]},
    ]
    assert [e["相对刀数"] for e in svc.replayable_events({424})] == [423, 425, 426]
    assert svc.mark_existing_delivered({426}) == 1
    assert [e["相对刀数"] for e in svc.replayable_events({424})] == [423, 425]
    assert svc.mark_event_delivered(423) is True
    assert svc.st["events"][0]["delivered"] is True
    assert [e["相对刀数"] for e in svc.replayable_events({424})] == [425]
    saved = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert saved["events"][0]["delivered"] is True


def test_minute_record_keeps_source_time(tmp_path):
    svc = CutService(DEFAULT_MODEL, tmp_path / "state.json", supports=2, advance=0.865,
                     decision_minutes=5, maintenance_enabled=False)
    frame = pd.DataFrame([
        {"采集时间": "2026-11-16 16:48:00", "轮次": 1, "支架编号": 1,
         "左前立柱压力": 30.0, "右前立柱压力": 29.0,
         "源时间": "2026-11-16 16:47:58", "异常": ""},
        {"采集时间": "2026-11-16 16:48:00", "轮次": 1, "支架编号": 2,
         "左前立柱压力": 31.0, "右前立柱压力": 30.0,
         "源时间": "2026-11-16 16:47:59", "异常": ""},
    ])
    rec = svc._minute_record(frame)
    assert rec["source_time"] == "2026-11-16 16:47:59"
    assert rec["l"] == [30.0, 31.0]


def test_opc_loop_replays_missing_event(tmp_path):
    cfg = SimpleNamespace(face=SimpleNamespace(id="f", n_supports=2),
                          source=SimpleNamespace(tag="opcua"))

    class _Db:
        def cut_nos(self, face_id):
            return {422}

    class _Svc:
        def __init__(self):
            self.cut = None

        def ingest_cut(self, cut, tag):
            self.cut = cut
            return [("reading", cut)]

    class _Rec:
        def __init__(self):
            self.marked = []

        def replayable_events(self, existing):
            assert existing == {422}
            return [{"相对刀数": 423, "推进距离_m": 1.5, "进刀时间": "2026-11-16 16:50:00",
                     "源时间": "2026-11-16 16:49:58", "left": [30.0, 31.0]}]

        def mark_event_delivered(self, cut_no):
            self.marked.append(cut_no)

    svc, rec, published = _Svc(), _Rec(), []
    rt = SimpleNamespace(face_id="f", db=_Db(), svc=svc)

    async def run(fn, *args):
        return fn(*args)

    def publish(msgs, **kwargs):
        published.append((msgs, kwargs))

    asyncio.run(opc_loop._replay_events(rt, cfg, rec, run, publish))
    assert rec.marked == [423]
    assert svc.cut["cut_no"] == 423 and svc.cut["source_time"] == "2026-11-16 16:49:58"
    assert published and published[0][1]["origin"] == "opcua-replay"


def test_hub_sequence_is_per_face():
    hub = Hub()
    hub.publish("a", "reading", {"n": 1})
    hub.publish("a", "prediction", {"n": 2})
    hub.publish("b", "reading", {"n": 3})
    assert hub.current_seq("a") == 2 and hub.current_seq("b") == 1
    assert json.loads(message("reading", {"n": 1}, 7))["seq"] == 7


def test_primary_algorithm_falls_back_when_disabled(tmp_path):
    cfg = load_test_config(tmp_path, algorithms=["RF_LSTM", "LightGBM"])
    face_cfg = cfg.for_face("40109")
    assert primary_algorithm(face_cfg) == "RF_LSTM"
    face_cfg.algorithm.primary = "PINN"
    assert primary_algorithm(face_cfg) == "RF_LSTM"   # 未启用 → 回退第一个
    face_cfg.algorithm.RF_LSTM = False
    assert primary_algorithm(face_cfg) == "LightGBM"


def test_per_face_review_override_does_not_change_global(tmp_path):
    cfg = load_test_config(tmp_path)
    store = ConfigStore(cfg.config_db)
    store.update_face_config("40109", "review", {"jump_mpa": 9.5, "sample_rate": 0.0,
                                                 "max_invalid_ratio": 0.5})
    fresh = load_config(store=store)
    assert fresh.for_face("40109").review.jump_mpa == 9.5
    assert fresh.for_face("40109").review.sample_rate == 0.0
    # 阻塞类安全阈值不允许按面放宽
    assert fresh.for_face("40109").review.max_invalid_ratio == 0.08
    assert fresh.review.jump_mpa == 15.0
    assert fresh.review.sample_rate == 0.04
