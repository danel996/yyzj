"""采集循环与服务的长期运行韧性（评估 P1-6..P1-13）：写库失败重试、检修门控、时钟跳变、
热加载互斥、模型文件缺失告警去重、旧版本清理。"""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pandas as pd

from tests._util import load_test_config
from yyzj.ingest.opcua import loop as opc_loop
from yyzj.ingest.opcua.clock import OpcClock
from yyzj.ingest.recognizer.tracker import CutTracker
from yyzj.server.service import Service
from yyzj.storage.db import Db
from yyzj.trainer import core


async def _run(fn, *args):
    return fn(*args)


class _Tracker(CutTracker):
    """只用 CutTracker 的事件/编号管理；ingest 不判刀。"""

    def ingest(self, frame, flush=False):
        return None


def _event(no, n=2):
    return {"相对刀数": no, "推进距离_m": float(no), "进刀时间": f"2026-01-01 00:{no:02d}:00",
            "left": [30.0] * n, "right": [30.0] * n, "delivered": False}


# ---------- P1-6 写库失败：退回队列、按序重试、不跳号 ----------

def test_failed_write_is_requeued_in_order(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=2)
    db = Db(cfg.db_path)
    db.insert_cut(cfg.face.id, 1, 1.0, "2026-01-01 00:01:00", [30.0, 30.0], "history", "auto_approved", {})
    tracker = _Tracker(tmp_path / "s.json", supports=2, advance=1.0, start_cut=2)
    tracker.st["events"] = [_event(2), _event(3)]
    tracker.st["next_cut_no"], tracker.st["next_distance_m"] = 4, 4.0

    calls, fail = [], {"on": True}

    def ingest_cut(cut, tag):
        calls.append(cut["cut_no"])
        if fail["on"]:
            raise RuntimeError("database is locked")
        db.insert_cut(cfg.face.id, cut["cut_no"], cut["distance_m"], cut["cut_time"], cut["values"],
                      "opcua", "auto_approved", {})
        return []

    updates = {}
    rt = SimpleNamespace(face_id=cfg.face.id, db=db, svc=SimpleNamespace(ingest_cut=ingest_cut),
                         opc_snapshot=lambda: {}, opc_update=lambda **kw: updates.update(kw),
                         ingest_lock=None)
    frame = pd.DataFrame()
    published = []

    async def cycle():
        return await opc_loop._ingest_cycle(rt, cfg, _run, tracker, lambda *a, **k: published.append(a), frame)

    # 第 2 刀写库失败：不抛异常（不触发 OPC 重连），第 3 刀也不能先入库
    assert asyncio.run(cycle()) == 0
    assert calls == [2] and db.max_cut(cfg.face.id) == 1

    # 故障恢复：下一周期按原顺序补入 2、3，不跳号
    fail["on"] = False
    assert asyncio.run(cycle()) == 2
    assert calls[1:] == [2, 3]
    assert db.cut_nos(cfg.face.id) == {1, 2, 3}
    assert tracker.take_new_events() == []


# ---------- P1-7 手动“恢复计刀”必须真正放开识别器 ----------

def test_external_gate_overrides_configured_maintenance_window(tmp_path):
    t = _Tracker(tmp_path / "s.json", supports=2, advance=1.0,
                 maintenance_start_hour=8, maintenance_end_hour=16, maintenance_enabled=True)
    noon = pd.Timestamp("2026-01-01 12:00:00")
    assert t._in_maintenance(noon) is True            # 无外部门控：按配置的检修时段
    t.external_gate = False                           # 采集循环判定“已手动恢复”
    assert t._in_maintenance(noon) is False
    t.external_gate = True
    assert t._in_maintenance(pd.Timestamp("2026-01-01 20:00:00")) is True


# ---------- P1-8 时钟跳变 ----------

class _TimeReader:
    def __init__(self, *values):
        self.values = list(values)

    async def read_server_time(self):
        return self.values.pop(0)


def test_clock_reports_jump_only_after_live_sync(tmp_path):
    clock = OpcClock(tmp_path / "clock.json", "opc.tcp://x")
    now = datetime.now().astimezone()
    asyncio.run(clock.sync(_TimeReader(now)))
    assert clock.take_jump() is None                  # 首次同步没有可比较的实时偏移
    asyncio.run(clock.sync(_TimeReader(datetime.now().astimezone() - timedelta(minutes=30))))
    jump = clock.take_jump()
    assert jump is not None and -1900 < jump["seconds"] < -1700
    assert clock.take_jump() is None                  # 取走即清除
    asyncio.run(clock.sync(_TimeReader(datetime.now().astimezone() - timedelta(minutes=30, seconds=1))))
    assert clock.take_jump() is None                  # 正常的秒级抖动不算


def test_backward_clock_does_not_overwrite_minute_evidence():
    rec = SimpleNamespace(st={"last_minute": "2026-01-01 10:30:00"})
    assert opc_loop._behind_recognizer(rec, [{"采集时间": "2026-01-01 10:10:20"}]) is True
    assert opc_loop._behind_recognizer(rec, [{"采集时间": "2026-01-01 10:30:40"}]) is False   # 同一分钟照常 upsert
    assert opc_loop._behind_recognizer(rec, [{"采集时间": "2026-01-01 10:31:00"}]) is False


def test_huge_forward_jump_caps_blank_bins(tmp_path):
    t = _Tracker(tmp_path / "s.json", supports=2, advance=1.0, decision_minutes=5, bins_window=10)
    t.st["bins"] = [dict(t="2026-01-01 10:00:00", l=[30.0, 30.0], r=[30.0, 30.0],
                         received_supports=2, source_time=None)]
    t._decision = lambda rec: None
    rec = dict(t="2030-01-01 10:00:00", l=[30.0, 30.0], r=[30.0, 30.0], received_supports=2, source_time=None)
    t._finish_minute(rec)                              # 4 年空档：不能生成 40 万个空 bin
    assert len(t.st["bins"]) == 10 and t.st["bins"][-1]["t"] == "2030-01-01 10:00:00"


# ---------- P1-12 热加载与标定互斥 ----------

def test_hot_reload_waits_for_ingest_lock(monkeypatch):
    async def scenario():
        cfg = SimpleNamespace(recognizer=SimpleNamespace(decision_minutes=5))
        order = []
        old = SimpleNamespace(numbering_snapshot=lambda: {"next_cut_no": 7})

        def fake_make(cfg, enabled=True, numbering=None, db=None):
            order.append("built")
            return object()

        monkeypatch.setattr(opc_loop, "make_recognizer", fake_make)
        lock = asyncio.Lock()
        rt = SimpleNamespace(face_id="f", db=None, recognizer=old, ingest_lock=lock,
                             recognizer_reload=asyncio.Event(), opc_update=lambda **kw: None)
        rt.recognizer_reload.set()
        rows = [{"采集时间": "2026-01-01 10:05:00"}]
        async with lock:                               # 操作员正在标定刀号
            task = asyncio.create_task(opc_loop._maybe_reload_recognizer(rt, cfg, old, _run, rows))
            await asyncio.sleep(0.05)
            assert order == []                         # 标定未结束，不能开始构造新识别器
        await task
        assert order == ["built"]

    asyncio.run(scenario())


# ---------- P1-10 模型文件缺失：只告警一次 ----------

def test_missing_model_files_alert_once(cfg, tmp_path):
    db = Db(tmp_path / "missing.db")
    face = cfg.face.id
    db.add_version("v0001", face, "active", "full", 1, 10, False, {}, None, algorithm="RF_LSTM")
    svc = Service(cfg, db)
    svc.reload_model()
    assert svc.unavailable.get("RF_LSTM", "").startswith("模型文件缺失")
    assert len(svc._pending_msgs) == 1                # 首次：一条告警
    alerts = lambda: [e for e in db.events_after(0) if e["type"] == "alert"]
    assert len(alerts()) == 1
    for _ in range(5):
        assert svc.reload_model() is False            # 之后每 2 秒的重载：无变化、无告警
    assert len(svc._pending_msgs) == 1
    assert len(alerts()) == 1                          # 持久化告警也只有一条，不会刷满 events 上限


# ---------- P1-11 旧版本清理 ----------

def test_prune_applies_to_real_data_versions(cfg, tmp_path):
    db = Db(tmp_path / "prune.db")
    face = cfg.face.id
    cfg.models_dir.mkdir(parents=True, exist_ok=True)
    made = []
    for k in range(core.KEEP_VERSIONS + 6):
        v = f"v{8000 + k:04d}"
        d = cfg.models_dir / v
        d.mkdir(parents=True, exist_ok=True)
        (d / "rf.joblib").write_bytes(b"x")
        (d / "meta.json").write_text("{}", encoding="utf-8")
        db.add_version(v, face, "archived", "finetune", 1, 2, False, {})      # includes_sim=False：现场真实数据
        made.append(v)
    db.add_version("v8999", face, "candidate", "finetune", 1, 2, False, {})
    (cfg.models_dir / "v8999").mkdir(parents=True, exist_ok=True)
    (cfg.models_dir / "v8999" / "rf.joblib").write_bytes(b"x")
    gone = core.prune_versions(cfg, db, log=lambda *_: None)
    assert gone, "真实数据版本也要按数量清理，否则 6 个月会累积到 GB 级"
    assert (cfg.models_dir / "v8999" / "rf.joblib").exists()                  # 待确认的 candidate 不删
    assert all((cfg.models_dir / v / "meta.json").exists() for v in gone)
