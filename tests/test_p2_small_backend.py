"""评估 P2-3 / P2-12 / P2-13：预测并发改写、断线后预热提示、热加载失败提示保留。"""
import asyncio
import threading
import time
from types import SimpleNamespace

from tests._util import load_test_config
from yyzj.ingest.opcua import loop as opc_loop
from yyzj.ingest.recognizer.tracker import CutTracker
from yyzj.server.service import Service
from yyzj.storage.db import Db


# ---------- P2-3 已评分的预测不能被覆盖；重新预测与接入互斥 ----------

def test_scored_prediction_is_never_overwritten(tmp_path):
    db = Db(tmp_path / "p.db")
    db.save_prediction("f", 5, 4, "v0001", [10.0, 11.0])
    db.save_prediction("f", 5, 4, "v0002", [12.0, 13.0])           # 还没评分：允许刷新（热加载后重新预测）
    assert db.get_prediction("f", 5)["model_version"] == "v0002"

    db.score_prediction("f", 5, 1.25, 2.5)                         # 第 5 刀实测到了，评分写入
    db.save_prediction("f", 5, 3, "v0003", [99.0, 99.0])           # 晚到的旧基准重新预测
    row = db.get_prediction("f", 5)
    assert row["model_version"] == "v0002" and row["values"] == [12.0, 13.0]
    assert row["mae"] == 1.25 and row["base_cut"] == 4             # mae 与当初的基准都还在


def test_refresh_prediction_waits_for_ingest(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=2)
    db = Db(cfg.db_path)
    db.insert_cut(cfg.face.id, 1, 1.0, "2026-01-01 01:00:00", [30.0, 30.0], "sim", "auto_approved", {})
    svc = Service(cfg, db)
    done = threading.Event()

    def refresh():
        svc.refresh_prediction()
        done.set()

    with svc._predict_lock:                                         # 模拟接入正在入库/评分
        worker = threading.Thread(target=refresh, daemon=True)
        worker.start()
        time.sleep(0.2)
        assert not done.is_set()                                   # 热加载那一路必须等接入结束
    worker.join(timeout=5)
    assert done.is_set()


# ---------- P2-12 断线/停机后预热 ----------

class _Warm(CutTracker):
    uses_warmup = True

    def ingest(self, frame, flush=False):
        return None


class _NoWarm(CutTracker):
    def ingest(self, frame, flush=False):
        return None


def _bin(effective):
    return dict(t="2026-01-01 10:00:00", l=[30.0] if effective else [None], r=[30.0], received_supports=1,
                source_time=None)


def test_warmup_status_counts_only_effective_bins(tmp_path):
    t = _Warm(tmp_path / "s.json", supports=1, advance=1.0, decision_minutes=5)
    t.st["bins"] = [_bin(True)] * 30 + [_bin(False)] * 40          # 断线补出来的空 bin 不算
    status = t.warmup_status()
    assert status["effective"] == 30 and status["ready"] is False
    assert status["need_minutes"] == (t.warmup - 30) * 5
    t.st["bins"] = [_bin(True)] * t.warmup
    assert t.warmup_status()["ready"] is True and t.warmup_status()["need_minutes"] == 0
    assert _NoWarm(tmp_path / "n.json", supports=1, advance=1.0).warmup_status() is None   # 逐刀快照不需要预热


def test_warmup_alerts_only_on_state_change():
    sent = []
    rt = SimpleNamespace(face_id="f", svc=SimpleNamespace(
        _alert=lambda level, source, msg: [("alert", {"level": level, "msg": msg})]))
    publish = lambda msgs, **kw: sent.extend(msgs)

    status = {"effective": 36, "warmup": 36, "ready": True, "need_minutes": 0}
    rec = SimpleNamespace(warmup_status=lambda: dict(status))
    state = {"ready": None}
    opc_loop._warmup_alert(rt, publish, rec, state)
    assert sent == []                                               # 启动时已就绪：只记基线，不提示

    status.update(effective=0, ready=False, need_minutes=180)       # 断线 8 小时后窗口清零
    opc_loop._warmup_alert(rt, publish, rec, state)
    opc_loop._warmup_alert(rt, publish, rec, state)                 # 状态没变：不重复提示
    assert len(sent) == 1 and sent[0][1]["level"] == 1
    assert "3.0 小时" in sent[0][1]["msg"] and "漏刀" in sent[0][1]["msg"]

    status.update(effective=36, ready=True, need_minutes=0)
    opc_loop._warmup_alert(rt, publish, rec, state)
    assert len(sent) == 2 and "预热完成" in sent[1][1]["msg"]

    sent.clear()
    opc_loop._warmup_alert(rt, publish, SimpleNamespace(warmup_status=lambda: None), {"ready": None})
    assert sent == []                                               # 不需要预热的识别器：不提示


# ---------- P2-13 热加载失败提示保留到下次成功 ----------

def _rt():
    opc = {}
    return SimpleNamespace(face_id="f", db=None, ingest_lock=None, recognizer_reload=asyncio.Event(),
                           svc=None, opc=opc,
                           opc_update=lambda **kw: opc.update(kw), opc_snapshot=lambda: dict(opc))


def test_reload_failure_survives_the_per_cycle_error_clearing(monkeypatch):
    async def run(fn, *args):
        return fn(*args)

    async def scenario():
        cfg = SimpleNamespace(recognizer=SimpleNamespace(decision_minutes=5))
        old = SimpleNamespace(numbering_snapshot=lambda: {"next_cut_no": 7})
        rt = _rt()
        rows = [{"采集时间": "2026-01-01 10:05:00"}]

        def broken(*a, **k):
            raise RuntimeError("bad model")

        monkeypatch.setattr(opc_loop, "make_recognizer", broken)
        rt.recognizer_reload.set()
        assert await opc_loop._maybe_reload_recognizer(rt, cfg, old, run, rows) is old
        assert "热加载失败" in rt.opc["last_error"]

        opc_loop._settle_error(rt)                                  # 下一轮采集成功后的清理
        assert "热加载失败" in rt.opc["last_error"]                  # 提示还在，没有一闪而过

        new = object()
        monkeypatch.setattr(opc_loop, "make_recognizer", lambda *a, **k: new)
        rt.recognizer_reload.set()
        assert await opc_loop._maybe_reload_recognizer(rt, cfg, old, run, rows) is new
        opc_loop._settle_error(rt)
        assert rt.opc["last_error"] is None                         # 热加载成功后才清掉

    asyncio.run(scenario())
