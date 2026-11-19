"""mock 演示面的出刀节奏：参数推算、配置校验、业务时钟、mock 进度核对。"""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from tests._util import load_test_config
from tests.test_opcua_mock import _free_port, _make, _wait_server
from yyzj.ingest import demo_pace
from yyzj.ingest.opcua.loop import _ingest_cycle
from yyzj.ingest.recognizer import plugins
from yyzj.server.profiles import _apply_demo_pace

SNAPSHOT = "40109-20261108"
TIMES = ["2025-12-18 01:00:00", "2025-12-18 02:15:00", "2025-12-18 03:30:00",
         "2025-12-18 05:35:00"]


def _src(**kw):
    base = {"tag": "mock", "demo_cut_seconds": 30.0, "demo_interval_seconds": 0.0}
    return SimpleNamespace(**(base | kw))


# ---------- 推算 ----------

def test_plan_derives_refresh_step_and_clock_from_history():
    plan = demo_pace.plan(_src(), TIMES)
    assert plan["refresh_seconds"] == 5.0           # 30 秒一刀，每刀读 6 次
    assert plan["interval_seconds"] == 4500.0       # 历史刀间隔中位数（75 分钟）
    assert plan["time_step_seconds"] == 750.0       # 6 次 × 750 秒 = 4500 秒
    # 起点 = 末刀 + 一个间隔：第 401 刀与第 400 刀之间也是正常间隔
    assert plan["clock_start"] == datetime(2025, 12, 18, 6, 50, 0)


def test_plan_interval_override_and_fallback():
    assert demo_pace.plan(_src(demo_interval_seconds=3600), TIMES)["interval_seconds"] == 3600
    plan = demo_pace.plan(_src(), [])
    assert plan["interval_seconds"] == demo_pace.FALLBACK_INTERVAL_SECONDS
    assert plan["clock_start"] is None


def test_field_face_never_gets_demo_pace():
    assert demo_pace.plan(_src(tag="opcua"), TIMES) is None
    assert demo_pace.plan(_src(demo_cut_seconds=0), TIMES) is None
    assert demo_pace.refresh_for(0.6) == demo_pace.MIN_REFRESH_SECONDS


# ---------- 配置校验 ----------

def test_profile_rewrites_refresh_for_demo_face():
    payload = {"source": {"tag": "mock", "demo_cut_seconds": 30, "refresh_seconds": 60,
                          "time_step_seconds": 300}}
    errors: list = []
    _apply_demo_pace(payload, errors)
    assert errors == []
    assert payload["source"]["refresh_seconds"] == 5.0
    assert payload["source"]["time_step_seconds"] == 0.0


@pytest.mark.parametrize("source", [
    {"tag": "opcua", "demo_cut_seconds": 30},       # 现场面不允许
    {"tag": "mock", "demo_cut_seconds": 3},         # 低于下限
    {"tag": "mock", "demo_cut_seconds": 900},       # 高于上限
    {"tag": "mock", "demo_cut_seconds": 0, "demo_interval_seconds": 3600},
])
def test_profile_rejects_bad_demo_settings(source):
    errors: list = []
    _apply_demo_pace({"source": dict(source)}, errors)
    assert errors


# ---------- 识别器撤销候选刀 ----------

def _frame(values, t, src=None):
    """src：整帧统一的源时间（mock 写帧时的时间戳）；None 表示源时间未知，走两帧去抖。"""
    return pd.DataFrame([
        {"采集时间": t, "轮次": 1, "支架编号": i + 1, "左前立柱压力": v, "右前立柱压力": v,
         "异常": "", "源时间": src}
        for i, v in enumerate(values)])


def _snapshot_service(tmp_path, n=2):
    cfg = load_test_config(tmp_path, n_supports=n, recognizer_id=SNAPSHOT)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0
    cfg.recognizer.start_cut = 411
    svc = plugins.of_cfg(cfg).load_plugin().create_service(
        cfg, model_path=None, state_file=cfg.path(cfg.recognizer.state))
    return cfg, svc


class _Rt:
    def __init__(self):
        self.face_id = "f"
        self.db = None
        self.opc: dict = {}
        self.cuts: list = []
        self.svc = SimpleNamespace(ingest_cut=lambda cut, tag: self.cuts.append(cut) or [])
        self.ingest_lock = asyncio.Lock()

    def opc_update(self, **kw):
        self.opc.update(kw)

    def opc_snapshot(self):
        return dict(self.opc)


def test_mismatched_mock_cut_is_discarded_without_burning_a_cut_no(tmp_path):
    """面已到第 411 刀、mock 却从 401 重放：这一刀不写库，刀号也不前进。"""
    cfg, svc = _snapshot_service(tmp_path)
    rt = _Rt()

    async def run(fn, *a, **kw):
        return fn(*a, **kw)

    async def cycle(values, t, mock_cut, src):
        return await _ingest_cycle(rt, cfg, run, svc, lambda *a, **kw: None,
                                   frame=_frame(values, t, src), mock_cut=mock_cut)

    async def scenario():
        # mock 一次性写完的完整帧：当轮就判刀，核对不一致当轮撤销
        assert await cycle([20.0, 21.0], "2026-01-01 00:00:00", 401, "2025-12-31 23:59:58") == 0
        assert rt.cuts == []
        assert "--start-cut 411" in rt.opc["demo"]["mismatch"]
        assert svc.numbering_snapshot()["next_cut_no"] == 411
        assert svc.st["events"] == []
        # 同一帧继续读到：不会再被当成新刀
        assert await cycle([20.0, 21.0], "2026-01-01 00:00:05", 401, "2025-12-31 23:59:58") == 0
        # mock 按正确刀号重启后恢复计刀，提示消失；完整帧当轮计刀
        assert await cycle([30.0, 31.0], "2026-01-01 00:00:15", 411, "2026-01-01 00:00:13") == 1
        assert [c["cut_no"] for c in rt.cuts] == [411]
        assert rt.opc["demo"]["mismatch"] is None

    asyncio.run(scenario())


def test_unknown_mock_cut_skips_the_check(tmp_path):
    cfg, svc = _snapshot_service(tmp_path)
    rt = _Rt()

    async def run(fn, *a, **kw):
        return fn(*a, **kw)

    async def scenario():
        for t in ("00", "05"):
            await _ingest_cycle(rt, cfg, run, svc, lambda *a, **kw: None,
                                frame=_frame([20.0, 21.0], f"2026-01-01 00:00:{t}"),
                                mock_cut=None)
        assert [c["cut_no"] for c in rt.cuts] == [411]

    asyncio.run(scenario())


# ---------- mock + 采集客户端 ----------

def test_cut_replay_holds_last_frame_when_face_is_past_the_data(tmp_path):
    from yyzj.ingest.mock_opcua import CutReplay

    cfg, _ = _make(tmp_path, fid="x", n=2)
    data = str(tmp_path / "history_x.xlsx")
    replay = CutReplay(cfg, data=data, start_cut=99)
    assert replay.exhausted
    assert replay.next()[1]["cut_no"] == 5 and replay.next() is None
    with pytest.raises(ValueError):
        CutReplay(cfg, data=data, start_cut=0)


def test_reader_reads_cut_index_and_steps_business_clock(tmp_path):
    asyncio.run(_run_reader(tmp_path))


async def _run_reader(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import OpcUaReader

    port = _free_port()
    cfg, _ = _make(tmp_path, fid="d", n=2, url=f"opc.tcp://127.0.0.1:{port}",
                   refresh_seconds=1)
    task = asyncio.create_task(serve(cfg, port, data=str(tmp_path / "history_d.xlsx"),
                                     start_cut=3, hold_seconds=30))
    try:
        await _wait_server(port)
        reader = OpcUaReader(cfg.source)
        reader.configure_demo(datetime(2025, 12, 18, 6, 50), 750.0,
                              demo_pace.cut_index_node_id(2))
        await reader.connect()
        first = await reader.read_rows()
        second = await reader.read_rows()
        await reader.close()
        assert reader.last_demo_cut_index == 3
        assert first[0]["采集时间"] == "2025-12-18 06:50:00"
        assert second[0]["采集时间"] == "2025-12-18 07:02:30"
        assert reader.last_time_source == "mock"
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def test_mock_has_no_config_db_dependency():
    """mock 与系统始终独立：不再读配置库、不再按演示面启动。"""
    from yyzj.ingest import mock_opcua

    assert not hasattr(mock_opcua, "resolve_face")
    with pytest.raises(SystemExit):
        mock_opcua.main(["--face", "auto"])


def test_mock_waits_then_starts_on_command_and_ignores_repeats(tmp_path):
    asyncio.run(_run_wait_and_start(tmp_path))


async def _run_wait_and_start(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import OpcUaReader, send_demo_start

    port = _free_port()
    cfg, _ = _make(tmp_path, fid="w", n=2, url=f"opc.tcp://127.0.0.1:{port}", refresh_seconds=1)
    task = asyncio.create_task(serve(cfg, port, data=str(tmp_path / "history_w.xlsx")))
    reader = OpcUaReader(cfg.source)
    try:
        await _wait_server(port)
        reader.configure_demo(None, 0.0, demo_pace.cut_index_node_id(2))
        await reader.connect()
        # 等待状态：压力为无效读数 -1，刀号 0（读不到），状态 waiting
        rows = await reader.read_rows()
        assert reader.last_demo_state == "waiting"
        assert reader.last_demo_cut_index is None
        assert all(float(r["左前立柱压力"]) == -1 for r in rows if r["左前立柱压力"] is not None)
        # 起始刀超出回放范围：保持等待并报 out_of_range
        assert await send_demo_start(cfg.source, 99, 30) == "out_of_range"
        # 合法指令：开始回放，从第 3 刀起
        assert await send_demo_start(cfg.source, 3, 30) == "running"
        await reader.read_rows()
        assert reader.last_demo_cut_index == 3 and reader.last_demo_state == "running"
        # 已在回放：再发指令一律忽略，不倒回
        await send_demo_start(cfg.source, 1, 5)
        await reader.read_rows()
        assert reader.last_demo_cut_index == 3
    finally:
        await reader.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


def test_send_demo_start_reports_unreachable_mock(tmp_path):
    from yyzj.ingest.opcua.client import send_demo_start

    cfg, _ = _make(tmp_path, fid="u", n=2, url=f"opc.tcp://127.0.0.1:{_free_port()}")
    cfg.source.timeout_seconds = 1
    with pytest.raises(ConnectionError):
        asyncio.run(send_demo_start(cfg.source, 1, 30))


def test_mock_reset_returns_to_waiting_and_can_restart(tmp_path):
    asyncio.run(_run_reset(tmp_path))


async def _run_reset(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import (OpcUaReader, send_demo_reset,
                                          send_demo_start)

    port = _free_port()
    cfg, _ = _make(tmp_path, fid="r", n=2, url=f"opc.tcp://127.0.0.1:{port}",
                   refresh_seconds=1)
    task = asyncio.create_task(serve(cfg, port, data=str(tmp_path / "history_r.xlsx")))
    reader = OpcUaReader(cfg.source)
    try:
        await _wait_server(port)
        reader.configure_demo(None, 0.0, demo_pace.cut_index_node_id(2))
        await reader.connect()
        assert await send_demo_start(cfg.source, 3, 30) == "running"
        await reader.read_rows()
        assert reader.last_demo_cut_index == 3

        reset = await send_demo_reset(cfg.source)
        assert reset == {"state": "waiting", "cut_index": 0}
        rows = await reader.read_rows()
        assert reader.last_demo_state == "waiting"
        assert reader.last_demo_cut_index is None
        assert all(float(r["左前立柱压力"]) == -1 for r in rows
                   if r["左前立柱压力"] is not None)

        assert await send_demo_start(cfg.source, 4, 30) == "running"
        await reader.read_rows()
        assert reader.last_demo_cut_index == 4
    finally:
        await reader.close()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
