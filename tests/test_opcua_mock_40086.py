"""40086 数据拆分、mock 等待 serve、快照识别器与独立联通测试。

覆盖：
- 原表 1025 刀 / 221 架，拆分后历史 1000 刀、mock 25 刀，拼回逐单元格一致；
- 40086 mock 默认端口/工作面/支架数/数据路径和 demo 控制节点；
- 默认等待 serve 开始指令：初始 -1/waiting，越界报 out_of_range，合法指令后回放；
- `--start-cut` 可跳过等待直接回放；
- 压力 String、Good、SourceTimestamp 为当前墙钟、右前复用左前。
"""
from __future__ import annotations

import asyncio
import ast
import contextlib
import inspect
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import openpyxl
import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "datas"
WHOLE_XLSX = DATA_DIR / "40108工作面矿压数据_左前立柱.xlsx"
HISTORY_XLSX = DATA_DIR / "40086历史_1-1000刀.xlsx"
MOCK_XLSX = DATA_DIR / "40086mock_1001-1025刀.xlsx"


def _read_rows(path: Path) -> tuple[str, list[tuple]]:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    title = ws.title
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    return title, rows


@pytest.fixture(scope="module")
def raw_tables():
    return {
        "whole": _read_rows(WHOLE_XLSX),
        "history": _read_rows(HISTORY_XLSX),
        "mock": _read_rows(MOCK_XLSX),
    }


def test_split_files_cover_original_cells(raw_tables):
    """两个输出文件的表头与原表一致；数据行拼回后逐单元格一致。"""
    whole_title, whole = raw_tables["whole"]
    history_title, history = raw_tables["history"]
    mock_title, mock = raw_tables["mock"]

    assert whole_title == history_title == mock_title == "Sheet1"
    # 原表：1 行表头 + 1025 刀 × 224 列（3 个信息列 + 221 架压力）
    assert len(whole) == 1026 and all(len(r) == 224 for r in whole)
    assert len(whole[0]) == 224 and whole[0][3:] == tuple(f"{i}#" for i in range(1, 222))
    # 历史：1001 行（含表头）；mock：26 行（含表头）
    assert len(history) == 1001 and all(len(r) == 224 for r in history)
    assert len(mock) == 26 and all(len(r) == 224 for r in mock)
    assert history[0] == whole[0] and mock[0] == whole[0]

    assert [int(r[0]) for r in history[1:]] == list(range(1, 1001))
    assert [int(r[0]) for r in mock[1:]] == list(range(1001, 1026))
    assert whole[1:] == history[1:] + mock[1:]


def test_split_pressure_matrix_matches_original():
    """按平台宽表解析后，压力矩阵拼回也是 (1025, 221) 且与原表一致。"""
    from yyzj.core import data as core_data

    whole, _ = core_data.load_history_file(WHOLE_XLSX, n_supports=221,
                                           support_spacing_m=1.75)
    history, _ = core_data.load_history_file(HISTORY_XLSX, n_supports=221,
                                             support_spacing_m=1.75)
    mock, _ = core_data.load_history_file(MOCK_XLSX, n_supports=221,
                                          support_spacing_m=1.75)
    assert whole.values.shape == (1025, 221)
    assert history.values.shape == (1000, 221)
    assert mock.values.shape == (25, 221)
    assert [int(x) for x in history.cut_no] == list(range(1, 1001))
    assert [int(x) for x in mock.cut_no] == list(range(1001, 1026))
    np.testing.assert_array_equal(np.vstack([history.values, mock.values]), whole.values)


def test_mock_defaults():
    from yyzj.ingest import mock_opcua_40086 as mock

    assert mock.DEMO_PORT == 40086
    assert mock.DATA_XLSX == "datas/40086mock_1001-1025刀.xlsx"
    assert mock.FACE_ID == "40086"
    assert mock.N_SUPPORTS == 221
    assert mock.STEP_M == 1.0
    assert mock.SUPPORT_SPACING_M == 1.75
    assert mock.FACE_LENGTH_M == 386.75
    assert mock.START_CUT_NODE == "demo/start_cut"
    assert mock.HOLD_SECONDS_NODE == "demo/hold_seconds"
    assert mock.RESET_NODE == "demo/reset"

    cfg = mock.demo_config()
    assert cfg.face.id == "40086"
    assert int(cfg.face.n_supports) == 221
    assert float(cfg.face.step_m) == 1.0
    assert cfg.source.url == "opc.tcp://127.0.0.1:40086"
    assert cfg.source.namespace_index == 2
    assert int(cfg.source.index_start) == 1
    assert int(cfg.source.index_end) == 221
    # 相对项目根目录解析到实际回放文件
    assert cfg.path(mock.DATA_XLSX) == MOCK_XLSX


def test_mock_module_does_not_import_old_mock_or_config_store():
    from yyzj.ingest import mock_opcua_40086 as mock

    tree = ast.parse(inspect.getsource(mock))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any(name == "yyzj.ingest.mock_opcua" or
                   name.startswith("yyzj.ingest.mock_opcua.") for name in imported), imported
    assert "yyzj.config_store" not in imported
    assert not hasattr(mock, "ConfigStore")
    assert not hasattr(mock, "load_config")
    assert not hasattr(mock, "BusinessClock")


def test_replay_starts_at_1001_and_returns_real_values(raw_tables):
    from yyzj.ingest import mock_opcua_40086 as mock

    cfg = mock.demo_config()
    replay = mock.CutReplay(cfg)
    assert replay.total == 25 and replay.remaining == 25

    whole = raw_tables["whole"][1]
    for offset in range(25):
        item = replay.next()
        assert item is not None
        left, info = item
        assert len(left) == 221
        assert info["cut_no"] == 1001 + offset
        # 原表压力值原样返回：不插值、不加噪、不随机加工
        assert left == [float(v) for v in whole[1001 + offset][3:]]
    assert replay.next() is None, "放完第 1025 刀后不应再产生下一刀"


def test_replay_start_cut_and_range_errors():
    from yyzj.ingest import mock_opcua_40086 as mock

    cfg = mock.demo_config()
    replay = mock.CutReplay(cfg, start_cut=1020)
    assert replay.remaining == 6
    assert replay.next()[1]["cut_no"] == 1020

    with pytest.raises(ValueError, match="1000"):
        mock.CutReplay(cfg, start_cut=1000)
    with pytest.raises(ValueError, match="1026"):
        mock.CutReplay(cfg, start_cut=1026)


def test_mock_waits_for_serve_start_command():
    asyncio.run(_run_waits_for_start())


def test_mock_start_cut_skips_waiting():
    asyncio.run(_run_start_cut_bypass())


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


async def _wait_server(port: int, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            return
        except OSError:
            await asyncio.sleep(0.1)
    raise TimeoutError(f"mock40086 未在 {timeout:g}s 内监听 127.0.0.1:{port}")


async def _wait_port_released(port: int, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", port))
            return
        except OSError:
            await asyncio.sleep(0.1)
        finally:
            sock.close()
    raise AssertionError(f"取消 mock 后端口 {port} 未释放")


async def _wait_for(client, state_node, cut_node, wanted_state: str,
                    cut_ok=None, timeout: float = 10.0) -> tuple[str, int]:
    deadline = time.monotonic() + timeout
    state, cut = "", 0
    while time.monotonic() < deadline:
        state = str(await state_node.read_value() or "")
        cut = int(await cut_node.read_value() or 0)
        if state == wanted_state and (cut_ok is None or cut_ok(cut)):
            return state, cut
        await asyncio.sleep(0.05)
    raise AssertionError(f"未进入状态 {wanted_state}：state={state} cut={cut}")


async def _run_waits_for_start() -> None:
    from asyncua import Client, ua

    from yyzj.ingest import mock_opcua_40086 as mock

    port = _free_port()
    cfg = mock.demo_config(port)
    task = asyncio.create_task(mock.serve(cfg, port, hold_seconds=0.5))
    try:
        await _wait_server(port)
        client = Client(f"opc.tcp://127.0.0.1:{port}")
        await client.connect()
        try:
            cut_node = client.get_node(f"ns=2;s={mock.CUT_INDEX_NODE}")
            state_node = client.get_node(f"ns=2;s={mock.STATE_NODE}")
            start_node = client.get_node(f"ns=2;s={mock.START_CUT_NODE}")
            hold_node = client.get_node(f"ns=2;s={mock.HOLD_SECONDS_NODE}")
            left = client.get_node("ns=2;s=shields/1/sensor/left_pressure1")
            right = client.get_node("ns=2;s=shields/1/sensor/right_pressure1")
            last_support = client.get_node("ns=2;s=shields/221/sensor/right_pressure1")

            # 未收到开始指令：waiting / cut_index=0 / 所有点位 -1
            assert str(await state_node.read_value()) == "waiting"
            assert int(await cut_node.read_value() or 0) == 0
            assert str(await left.read_value()) == "-1"

            # 越界起点：out_of_range，且不出刀
            await hold_node.write_value(ua.DataValue(
                ua.Variant(0.5, ua.VariantType.Double)))
            await start_node.write_value(ua.DataValue(
                ua.Variant(1000, ua.VariantType.Int32)))
            await _wait_for(client, state_node, cut_node, "out_of_range", timeout=5)
            assert int(await cut_node.read_value() or 0) == 0

            # 合法起点：从 1001 开始回放
            await start_node.write_value(ua.DataValue(
                ua.Variant(1001, ua.VariantType.Int32)))
            deadline = time.monotonic() + 10.0
            cut = 0
            state = ""
            while time.monotonic() < deadline:
                state = str(await state_node.read_value() or "")
                cut = int(await cut_node.read_value() or 0)
                if state == "running" and 1001 <= cut <= 1025:
                    break
                await asyncio.sleep(0.05)
            assert state == "running" and 1001 <= cut <= 1025, (state, cut)

            left_dv = await left.read_data_value()
            right_dv = await right.read_data_value()
            last_dv = await last_support.read_data_value()
            for dv in (left_dv, right_dv, last_dv):
                assert dv.Value is not None
                assert dv.Value.VariantType == ua.VariantType.String
                assert not dv.StatusCode.is_bad()
                assert dv.SourceTimestamp is not None
            assert str(left_dv.Value.Value) != "-1"
            # SourceTimestamp 是当前墙钟，业务时间由 serve 统一推算
            stamp = left_dv.SourceTimestamp.astimezone(timezone.utc)
            assert abs((stamp - datetime.now(timezone.utc)).total_seconds()) < 60
            # 原表只有左前一路：右前复用左前，不造偏移
            assert left_dv.Value.Value == right_dv.Value.Value
            data_type = await left.read_data_type()
            assert getattr(data_type, "Identifier", None) == ua.ObjectIds.String
        finally:
            await client.disconnect()
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await _wait_port_released(port)


async def _run_start_cut_bypass() -> None:
    from asyncua import Client

    from yyzj.ingest import mock_opcua_40086 as mock

    port = _free_port()
    cfg = mock.demo_config(port)
    task = asyncio.create_task(mock.serve(
        cfg, port, start_cut=1001, hold_seconds=0.5))
    try:
        await _wait_server(port)
        client = Client(f"opc.tcp://127.0.0.1:{port}")
        await client.connect()
        try:
            cut_node = client.get_node(f"ns=2;s={mock.CUT_INDEX_NODE}")
            state_node = client.get_node(f"ns=2;s={mock.STATE_NODE}")
            await _wait_for(client, state_node, cut_node, "running",
                            cut_ok=lambda value: 1001 <= value <= 1025)
            cut = int(await cut_node.read_value() or 0)
            assert 1001 <= cut <= 1025, cut
        finally:
            await client.disconnect()
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await _wait_port_released(port)


def test_mock_reset_returns_to_waiting_and_can_restart():
    asyncio.run(_run_reset_40086())


async def _run_reset_40086() -> None:
    from asyncua import Client

    from yyzj.ingest import mock_opcua_40086 as mock
    from yyzj.ingest.opcua.client import send_demo_reset, send_demo_start

    port = _free_port()
    cfg = mock.demo_config(port)
    task = asyncio.create_task(mock.serve(cfg, port, hold_seconds=1.0))
    try:
        await _wait_server(port)
        assert await send_demo_start(cfg.source, 1001, 1.0) == "running"
        client = Client(f"opc.tcp://127.0.0.1:{port}")
        await client.connect()
        try:
            cut_node = client.get_node(f"ns=2;s={mock.CUT_INDEX_NODE}")
            state_node = client.get_node(f"ns=2;s={mock.STATE_NODE}")
            await _wait_for(client, state_node, cut_node, "running",
                            cut_ok=lambda value: 1001 <= value <= 1025)

            reset = await send_demo_reset(cfg.source)
            assert reset == {"state": "waiting", "cut_index": 0}
            await _wait_for(client, state_node, cut_node, "waiting",
                            cut_ok=lambda value: value == 0)

            assert await send_demo_start(cfg.source, 1002, 1.0) == "running"
            await _wait_for(client, state_node, cut_node, "running",
                            cut_ok=lambda value: 1002 <= value <= 1025)
        finally:
            await client.disconnect()
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await _wait_port_released(port)
