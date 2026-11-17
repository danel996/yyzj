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


def test_history_replay_reads_standard_wide_table(tmp_path):
    from yyzj.ingest.mock_opcua import HistoryReplay

    history = _history(tmp_path / "history.xlsx", 2, 2)
    cfg, store = _make(tmp_path)
    row = store.get_face("r")
    row["history_xlsx"] = history.as_posix()
    store.update_face("r", row, row["revision"])
    cfg = load_config(store=store, overrides={
        "paths": {"workspaces_dir": str(tmp_path / "var" / "faces")},
    }).for_face("r")
    replay = HistoryReplay(cfg)
    assert replay.total == 2
    first = replay.next()
    assert first["cut_no"] == 1
    assert first["values"] == [31.0, 32.0]
    assert len(first["right"]) == 2
    assert first["right"][0] != first["values"][0]
    assert first["right"][1] != first["values"][1]
    second = replay.next()
    assert second["cut_no"] == 2
    assert second["values"] == [32.0, 33.0]
    assert second["right"][0] != second["values"][0]
    assert second["right"][1] != second["values"][1]
    assert replay.next() is None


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
    task = asyncio.create_task(serve(cfg, port))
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
        assert any(row["左前立柱压力"] != row["右前立柱压力"] for row in rows)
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
    task = asyncio.create_task(serve(cfg, port))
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
