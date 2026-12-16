"""检修窗口、OPC 时钟和识别内核 pause/resume。"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from threading import Lock
from types import SimpleNamespace

from yyzj.ingest.opcua.clock import OpcClock
from yyzj.ingest.opcua.loop import _should_pause
from tests._util import CutService
from yyzj.maintenance import (clock_warning, in_maintenance, next_maintenance_end,
                              next_maintenance_start)
from tests._util import DEFAULT_MODEL


def _dt(text):
    return datetime.fromisoformat(text).astimezone()


def test_in_maintenance_boundaries_and_cross_midnight():
    assert not in_maintenance(_dt("2026-11-13T08:00:00"), 0, 0)
    assert in_maintenance(_dt("2026-11-13T08:00:00"), 8, 16)
    assert not in_maintenance(_dt("2026-11-13T16:00:00"), 8, 16)
    assert in_maintenance(_dt("2026-11-13T23:00:00"), 22, 6)
    assert in_maintenance(_dt("2026-11-13T05:59:00"), 22, 6)
    assert not in_maintenance(_dt("2026-11-13T06:00:00"), 22, 6)


def test_next_maintenance_start_and_end():
    now = _dt("2026-11-13T07:00:00")
    assert next_maintenance_start(now, 8, 16) == _dt("2026-11-13T08:00:00")
    assert next_maintenance_start(_dt("2026-11-13T09:00:00"), 8, 16) == _dt("2026-11-14T08:00:00")
    assert next_maintenance_end(_dt("2026-11-13T09:00:00"), 8, 16) == _dt("2026-11-13T16:00:00")
    assert next_maintenance_end(_dt("2026-11-13T23:00:00"), 22, 6) == _dt("2026-11-14T06:00:00")
    assert next_maintenance_start(now, 0, 0) is None


def test_clock_warning_timezone_and_offset():
    assert "疑似时区" in clock_warning(8 * 3600)
    assert "快" in clock_warning(120)
    assert "慢" in clock_warning(-120)
    assert clock_warning(30) is None
    assert clock_warning(None) is None


class _Reader:
    def __init__(self, value):
        self.value = value

    async def read_server_time(self):
        return self.value


def test_opc_clock_sync_and_persist(tmp_path):
    path = tmp_path / "opc_clock.json"
    clock = OpcClock(path, "opc.tcp://127.0.0.1:1")
    asyncio.run(clock.sync(_Reader(datetime.now(timezone.utc) + timedelta(seconds=120))))
    snap = clock.snapshot()
    assert snap["source"] == "opc"
    assert 100 <= snap["offset_seconds"] <= 140
    assert "快" in snap["warning"]
    assert path.is_file()

    # 换 OPC server 后旧偏移不应复用
    other = OpcClock(path, "opc.tcp://127.0.0.1:2")
    assert other.offset_seconds is None
    assert other.source == "local"


class _FixedClock:
    def __init__(self, now):
        self._now = now

    def now(self):
        return self._now, "opc"


def test_should_pause_respects_manual_override():
    cfg = SimpleNamespace(recognizer=SimpleNamespace(
        maintenance_start_hour=8, maintenance_end_hour=16))
    rt = SimpleNamespace(opc_lock=Lock(), maintenance={"mode": "auto", "until": None})
    clock = _FixedClock(_dt("2026-11-13T09:00:00"))
    assert _should_pause(rt, cfg, clock)[0] is True

    rt.maintenance = {"mode": "resume", "until": "2026-11-14T08:00:00+08:00"}
    assert _should_pause(rt, cfg, clock)[0] is False

    rt.maintenance = {"mode": "resume", "until": "2026-11-13T08:00:00+08:00"}
    assert _should_pause(rt, cfg, clock)[0] is True
    assert rt.maintenance["mode"] == "auto"

    clock = _FixedClock(_dt("2026-11-13T07:00:00"))
    rt.maintenance = {"mode": "auto", "until": None}
    assert _should_pause(rt, cfg, clock)[0] is False


def test_cut_service_pause_resume_skips_gap(tmp_path):
    svc = CutService(
        DEFAULT_MODEL, tmp_path / "state.json", supports=172, advance=0.865,
        start_cut=1, base_distance=0.0, decision_minutes=5,
        maintenance_start_hour=8, maintenance_end_hour=16,
        maintenance_enabled=False,
    )
    fake = {"t": "2026-11-13 07:55:00", "l": [30.0] * 172, "r": [30.0] * 172,
            "received_supports": 172}
    svc.st["bins"] = [dict(fake) for _ in range(80)]
    svc.st["last_minute"] = "2026-11-13 07:55:00"
    svc.st["active"] = True
    svc.st["quiet"] = 1
    svc.st["pending"] = dict(fake)
    svc.st["minute_history"] = [dict(fake) for _ in range(10)]
    svc._decision = lambda rec: None

    svc.pause_for_maintenance()
    assert svc.st["pending"] is None
    assert svc.st["active"] is False
    assert svc.st["maintenance_gap"] is True
    assert len(svc.st["bins"]) == 80

    svc.resume_after_maintenance()
    assert svc.st["minute_history"] == []
    assert len(svc.st["bins"]) == 80

    rec = {"t": "2026-11-13 16:00:00", "l": [30.0] * 172, "r": [30.0] * 172,
           "received_supports": 172}
    svc._finish_minute(rec)
    # 80 个旧 bin + 新记录，截断后仍是 80；关键是没有补 96 个空 bin。
    assert len(svc.st["bins"]) == 80
    assert svc.st["bins"][-1]["t"] == "2026-11-13 16:00:00"
    assert all(b["l"][0] == 30.0 for b in svc.st["bins"])
    assert svc.st["maintenance_gap"] is False


def test_reconnect_gap_survives_pre_gap_pending_minute(tmp_path):
    """断线重连后，断线前未完成的 pending 分钟不能先消费掉缺口标记。"""
    svc = CutService(
        DEFAULT_MODEL, tmp_path / "state.json", supports=172, advance=0.865,
        start_cut=1, base_distance=0.0, decision_minutes=5,
        maintenance_start_hour=8, maintenance_end_hour=16,
        maintenance_enabled=False,
    )
    fake = {"t": "2026-11-13 07:55:00", "l": [30.0] * 172, "r": [30.0] * 172,
            "received_supports": 172}
    svc.st["bins"] = [dict(fake) for _ in range(80)]
    svc.st["last_minute"] = "2026-11-13 08:00:00"  # 判断周期边界
    svc._decision = lambda rec: None
    svc.mark_reconnect_gap()

    # 断线前遗留的 pending 先完成：stamp <= gap_after，不得消费缺口标记
    pre = {"t": "2026-11-13 08:00:00", "l": [30.0] * 172, "r": [30.0] * 172,
           "received_supports": 172}
    svc._finish_minute(pre)
    assert svc.st["maintenance_gap"] is True

    # 重连后的第一分钟：跳过整段空 bin，80 窗有效历史保留
    post = {"t": "2026-11-13 16:00:00", "l": [31.0] * 172, "r": [31.0] * 172,
            "received_supports": 172}
    svc._finish_minute(post)
    assert svc.st["maintenance_gap"] is False
    assert len(svc.st["bins"]) == 80
    assert svc.st["bins"][-1]["t"] == post["t"] and svc.st["bins"][-1]["l"][0] == 31.0
    assert all(b["l"][0] is not None for b in svc.st["bins"])  # 未补整段空 bin
    assert svc.warmup_status()["effective"] == 80
