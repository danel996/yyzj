"""采集循环与服务的长期运行韧性：检修门控、热加载互斥、模型校验失败禁用、旧版本清理。"""
import asyncio
from types import SimpleNamespace

import pandas as pd

from yyzj.ingest.opcua import loop as opc_loop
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


# ---------- P1-10 模型文件缺失：加载时校验一次，失败即禁用 ----------

def test_missing_model_files_disable_algorithm_once(cfg, tmp_path):
    db = Db(tmp_path / "missing.db")
    face = cfg.face.id
    db.add_version("v0001", face, "active", "full", 1, 10, False, {}, None, algorithm="RF_LSTM")
    svc = Service(cfg, db)
    svc.reload_model()
    assert svc.unavailable.get("RF_LSTM", "").startswith("模型文件缺失")
    assert len(svc._pending_msgs) == 1                # 首次：一条告警
    alerts = lambda: [e for e in db.events_after(0) if e["type"] == "alert"]
    assert len(alerts()) == 1
    for _ in range(5):                                # 失败版本已记录：不重复校验、不重复告警
        assert svc.reload_model() is False
    assert svc.unavailable.get("RF_LSTM", "").startswith("模型文件缺失")
    assert len(svc._pending_msgs) == 1
    assert len(alerts()) == 1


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
