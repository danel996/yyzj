"""OPC 循环的检修暂停/恢复路径（不连真实 OPC）。"""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

from yyzj.ingest.opcua import loop as opc_loop
from yyzj.server.faces import FaceRuntime
from tests._util import load_test_config


def test_recognizer_hot_reload_only_at_decision_boundary(monkeypatch):
    async def scenario():
        cfg = SimpleNamespace(recognizer=SimpleNamespace(decision_minutes=5))
        old = SimpleNamespace(numbering_snapshot=lambda: {"next_cut_no": 42})
        new = object()
        captured = {}

        def fake_make(cfg, enabled=True, numbering=None, db=None):
            captured["numbering"] = numbering
            return new

        monkeypatch.setattr(opc_loop, "make_recognizer", fake_make)
        updates = {}
        rt = SimpleNamespace(
            face_id="f", db=object(), recognizer=old,
            recognizer_reload=asyncio.Event(),
            opc_update=lambda **changes: updates.update(changes),
        )
        async def run(fn, *args):
            return fn(*args)

        rt.recognizer_reload.set()
        rows = [{"采集时间": "2026-01-01 10:06:00"}]
        assert await opc_loop._maybe_reload_recognizer(rt, cfg, old, run, rows) is old
        assert rt.recognizer_reload.is_set()

        rows = [{"采集时间": "2026-01-01 10:05:00"}]
        assert await opc_loop._maybe_reload_recognizer(rt, cfg, old, run, rows) is new
        assert rt.recognizer is new
        assert not rt.recognizer_reload.is_set()
        assert captured["numbering"] == {"next_cut_no": 42}

        # 加载失败保持旧模型继续运行
        def broken(*args, **kwargs):
            raise RuntimeError("bad model")

        monkeypatch.setattr(opc_loop, "make_recognizer", broken)
        kept = object()
        rt.recognizer = kept
        rt.recognizer_reload.set()
        assert await opc_loop._maybe_reload_recognizer(rt, cfg, kept, run, rows) is kept
        assert "热加载失败" in updates["last_error"]

    asyncio.run(scenario())



class _Reader:
    instances = []

    def __init__(self, source, **kwargs):
        self.source = source
        self.connects = 0
        self.closed = 0
        _Reader.instances.append(self)

    async def connect(self):
        self.connects += 1

    async def close(self):
        self.closed += 1

    async def read_rows(self):
        return []

    async def read_server_time(self):
        return datetime.now().astimezone()


class _Clock:
    def __init__(self, path, url):
        self.fixed = datetime(2026, 11, 13, 9, 0).astimezone()

    def now(self):
        return self.fixed, "opc"

    async def sync(self, reader):
        return None

    def snapshot(self):
        return {
            "local": self.fixed.isoformat(), "opc": self.fixed.isoformat(),
            "offset_seconds": 0.0, "source": "opc", "synced_at": self.fixed.isoformat(),
            "stale": False, "error": None, "warning": None,
        }


class _Recognizer:
    def __init__(self):
        self.paused = 0
        self.resumed = 0

    def ingest(self, frame, flush=False):
        return None

    def take_new_events(self):
        return []

    def pause_for_maintenance(self):
        self.paused += 1

    def resume_after_maintenance(self):
        self.resumed += 1


def test_live_payload_maps_supports_and_skips_invalid(tmp_path):
    """实时轮廓按支架编号对齐：缺测/非数值转 null，全部无效时不推送。

    刀号口径（大屏整改）：live 的 cut_no 是当前刀 K = next_cut_no − 1，
    distance 同理回退一步；40109 识别器确认第 K 刀后 live 的 cut_no == K。
    """
    cfg = load_test_config(tmp_path, fid="40109", n_supports=3)
    rows = [
        {"支架编号": 1, "左前立柱压力": 31.2, "右前立柱压力": 30.0,
         "采集时间": "2026-11-13 09:00:00"},
        {"支架编号": 2, "左前立柱压力": None, "采集时间": "2026-11-13 09:00:00"},
        {"支架编号": 3, "左前立柱压力": "bad", "采集时间": "2026-11-13 09:00:00"},
    ]

    class _Rec:
        def numbering_snapshot(self):
            return {"next_cut_no": 12, "next_distance_m": 9.93}

    payload = opc_loop._live_payload(cfg, _Rec(), rows, {"confirmed_until_cut": 10,
                                                          "numbering_confirmed": 0})
    assert payload == {
        "values": [31.2, None, None],
        "at": "2026-11-13 09:00:00",
        "cut_no": 11,                                  # 当前刀 = next_cut_no − 1
        "distance_m": round(9.93 - cfg.face.step_m, 6),
        "numbering": "inferred",                       # 11 > 已确认水位 10 且未确认
    }
    assert opc_loop._live_payload(cfg, _Rec(), []) is None

    # 已确认编号（confirmed 到位）时当前刀角标为 confirmed
    payload = opc_loop._live_payload(cfg, _Rec(), rows, {"confirmed_until_cut": 11,
                                                         "numbering_confirmed": 1})
    assert payload["numbering"] == "confirmed"


def test_opc_loop_reconnects_on_event(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0

    _Reader.instances.clear()
    recognizer = _Recognizer()
    monkeypatch.setattr(opc_loop, "OpcUaReader", _Reader)
    monkeypatch.setattr(opc_loop, "OpcClock", _Clock)
    monkeypatch.setattr(opc_loop, "make_recognizer", lambda cfg, enabled=True, numbering=None, db=None: recognizer)

    rt = FaceRuntime(face_id="40109", cfg=cfg, db=None, svc=SimpleNamespace())

    async def run(fn, *args):
        return fn(*args)

    def publish(*args, **kwargs):
        return None

    async def scenario():
        task = asyncio.create_task(
            opc_loop.opcua_face_loop(rt, None, None, publish, run))
        try:
            for _ in range(100):
                await asyncio.sleep(0.02)
                if rt.opc_snapshot().get("connected"):
                    break
            assert rt.opc_snapshot().get("connected") is True
            assert _Reader.instances
            reader = _Reader.instances[-1]
            assert reader.connects == 1

            rt.reconnect_event.set()
            for _ in range(100):
                await asyncio.sleep(0.02)
                if reader.closed >= 1 and reader.connects >= 2:
                    break
            assert reader.closed >= 1
            assert reader.connects >= 2
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_opc_loop_pauses_and_manual_resume(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    cfg.recognizer.maintenance_start_hour = 8
    cfg.recognizer.maintenance_end_hour = 16

    recognizer = _Recognizer()
    monkeypatch.setattr(opc_loop, "OpcUaReader", _Reader)
    monkeypatch.setattr(opc_loop, "OpcClock", _Clock)
    monkeypatch.setattr(opc_loop, "make_recognizer", lambda cfg, enabled=True, numbering=None, db=None: recognizer)

    rt = FaceRuntime(face_id="40109", cfg=cfg, db=None, svc=SimpleNamespace())
    published = []

    async def run(fn, *args):
        return fn(*args)

    def publish(*args, **kwargs):
        published.append(args)

    async def scenario():
        task = asyncio.create_task(
            opc_loop.opcua_face_loop(rt, None, None, publish, run))
        for _ in range(50):
            await asyncio.sleep(0.02)
            if rt.opc_snapshot().get("maintenance_paused"):
                break
        assert rt.opc_snapshot().get("maintenance_paused") is True
        assert recognizer.paused == 1

        # 手动恢复：until 在明天，循环应离开暂停并重新连接。
        until = datetime(2026, 11, 14, 8, 0).astimezone()
        with rt.opc_lock:
            rt.maintenance["mode"] = "resume"
            rt.maintenance["until"] = until.isoformat()
        rt.maintenance_event.set()
        for _ in range(50):
            await asyncio.sleep(0.02)
            if not rt.opc_snapshot().get("maintenance_paused"):
                break
        assert rt.opc_snapshot().get("maintenance_paused") is False
        assert recognizer.resumed == 1
        assert _Reader.instances[-1].connects >= 1
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
