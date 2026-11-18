"""OPC UA mock 与内置客户端的最小联通测试。"""
import asyncio
import contextlib
import socket
from pathlib import Path

from asyncua import ua

from tests._util import face_payload
from yyzj.config import load_config
from yyzj.config_store import ConfigStore


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _history(path: Path, n: int = 2, cuts: int = 5) -> Path:
    import pandas as pd

    header = ["相对刀数", "推进距离/m", "进刀时间"] + [f"{i}#" for i in range(1, n + 1)]
    rows = [header]
    for cut in range(1, cuts + 1):
        rows.append([cut, round(cut * 0.865, 3), f"2025-11-07 0{cut}:00:00"]
                    + [30.0 + cut + i for i in range(n)])
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    return path


def _make(base: Path, fid: str = "r", n: int = 2, **source):
    store = ConfigStore(base / "config" / "yyzj.db")
    history = _history(base / f"history_{fid}.xlsx", n)
    payload = face_payload(base, fid=fid, n_supports=n, history_xlsx=history.as_posix())
    payload["source"].update({"tag": "mock", **source})
    store.create_face(payload)
    cfg = load_config(store=store, overrides={
        "paths": {"workspaces_dir": str(base / "var" / "faces")},
    })
    return cfg.for_face(fid), store


def test_cut_replay_returns_real_values_unmodified(tmp_path):
    """mock 只回放表里的真实值：不加噪声、不造卸载脉冲，每刀原样一帧。"""
    from yyzj.ingest.mock_opcua import CutReplay

    history = _history(tmp_path / "tpl_g.xlsx", 2, 3)
    cfg, _ = _make(tmp_path, fid="g", n=2)
    replay = CutReplay(cfg, data=str(history))
    assert replay.total == 3 and replay.remaining == 3
    # _history 的第 cut 刀压力是 [30+cut, 31+cut]
    for cut in (1, 2, 3):
        left, info = replay.next()
        assert left == [30.0 + cut, 31.0 + cut]
        assert info["cut_no"] == cut
    # 发完即停止，不循环
    assert replay.next() is None and replay.remaining == 0


def test_cut_replay_start_cut_resumes_from_middle(tmp_path):
    from yyzj.ingest.mock_opcua import CutReplay

    cfg, _ = _make(tmp_path, fid="c", n=2)
    replay = CutReplay(cfg, data=str(tmp_path / "history_c.xlsx"), start_cut=4)
    assert replay.remaining == 2
    assert replay.next()[1]["cut_no"] == 4
    # 早于回放数据首刀的起点报错；晚于末刀的起点见 test_demo_pace（保持最后一帧）
    try:
        CutReplay(cfg, data=str(tmp_path / "history_c.xlsx"), start_cut=0)
    except ValueError as exc:
        assert "0" in str(exc)
    else:
        raise AssertionError("早于首刀的 start_cut 应报错")


def test_mock_source_has_no_fake_data_helpers():
    """旧的随机游走/抖动/人造右前偏移已移除。"""
    from yyzj.ingest import mock_opcua

    for name in ("PressureWalk", "SAMPLES_PER_CYCLE", "TEMPLATE_XLSX"):
        assert not hasattr(mock_opcua, name)


def test_shipped_split_files_match_original_table():
    """拆分出的两个文件合起来就是原表，且刀号连续（前 400 刀历史 + 22 刀 mock）。"""
    import numpy as np

    from yyzj.core import data as core_data

    root = Path(__file__).resolve().parent.parent / "datas"
    whole, _ = core_data.load_history_file(root / "40109总推进距离矿压数据.xlsx", n_supports=172)
    hist, _ = core_data.load_history_file(root / "40109历史_1-400刀.xlsx", n_supports=172)
    mock, _ = core_data.load_history_file(root / "40109mock_401-422刀.xlsx", n_supports=172)
    assert len(hist) == 400 and len(mock) == len(whole) - 400
    assert [int(x) for x in hist.cut_no] == list(range(1, 401))
    assert int(mock.cut_no[0]) == 401
    np.testing.assert_array_equal(np.vstack([hist.values, mock.values]), whole.values)


def test_mock_server_exposes_string_node_ids(tmp_path):
    asyncio.run(_run(tmp_path))


def test_probe_reports_namespace_and_samples(tmp_path):
    asyncio.run(_run_probe(tmp_path))


async def _wait_server(port: int, timeout: float = 10.0) -> None:
    """等待 mock server 监听端口，避免 Windows 上固定 sleep 不够导致偶发 ConnectionRefused。"""
    import time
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
    raise TimeoutError(f"mock server 未在 {timeout:g}s 内监听 127.0.0.1:{port}")


async def _run(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import OpcUaReader

    port = _free_port()
    cfg, _ = _make(tmp_path, fid="m", n=2,
                   url=f"opc.tcp://127.0.0.1:{port}",
                   node_id_template="ns={namespace};s=shields/{index}/sensor/{point_id}",
                   refresh_seconds=1)
    task = asyncio.create_task(serve(cfg, port, data=str(tmp_path / "history_m.xlsx"), start_cut=1, hold_seconds=0.2))
    try:
        await _wait_server(port)
        reader = OpcUaReader(cfg.source)
        await reader.connect()
        rows = await reader.read_rows()
        client = reader.client
        assert client is not None
        root = await client.nodes.objects.get_child(ua.QualifiedName("Alz液压支架", 2))
        support = await root.get_child(ua.QualifiedName("1", 2))
        group = await support.get_child(ua.QualifiedName("传感器", 2))
        names = []
        for child in await group.get_children():
            browse = await child.read_browse_name()
            names.append((browse.Name, browse.NamespaceIndex))
        await reader.close()
        assert len(rows) == 2
        assert set(rows[0]) >= {"采集时间", "支架编号", "左前立柱压力", "右前立柱压力"}
        assert rows[0]["左前立柱压力"] is not None
        # mock 现在写 SourceTimestamp：源时间不再为空
        assert rows[0]["源时间"]
        # 原表只有左前一路：右前与左前相同，不再造偏移值
        assert all(row["左前立柱压力"] == row["右前立柱压力"] for row in rows)
        assert names == [("左前立柱压力", 2), ("右前立柱压力", 2)]
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def _run_probe(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.probe import probe

    port = _free_port()
    cfg, _ = _make(tmp_path, fid="p", n=2,
                   url=f"opc.tcp://127.0.0.1:{port}",
                   node_id_template="ns={namespace};s=shields/{index}/sensor/{point_id}",
                   refresh_seconds=1)
    task = asyncio.create_task(serve(cfg, port, data=str(tmp_path / "history_p.xlsx"), start_cut=1, hold_seconds=0.2))
    try:
        await _wait_server(port)
        result = await probe(cfg.source)
        assert result["ok"] is True
        assert result["connected"] is True
        assert result["tested_supports"] == [1, 2]
        assert result["rows"] == 4
        assert any(item["index"] == 2 for item in result["namespaces"])
        assert all(item["data_type"] == "String" for item in result["samples"])
        assert all(item["status"] == "Good" for item in result["samples"])
        assert result["warnings"] == []
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
