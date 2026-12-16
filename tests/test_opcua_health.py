"""OPC 连接断开时必须上抛，避免顶栏“已连接”和弹层错误互相矛盾。"""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from asyncua import ua
from asyncua.client.ua_client import UaClientState

from yyzj.ingest.opcua import loop as opc_loop
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.ingest.opcua.clock import OpcClock
from yyzj.server.faces import FaceRuntime
from tests._util import load_test_config


class _FakeClient:
    def __init__(self, *, state=UaClientState.CONNECTED, exc=None, status=None):
        self.state = state
        self.exc = exc
        self.status = status
        self.reads = 0

    def get_node(self, node_id):
        return node_id

    async def read_attributes(self, nodes):
        self.reads += 1
        if self.exc is not None:
            raise self.exc
        if self.status is not None:
            return [
                ua.DataValue(ua.Variant(1.0, ua.VariantType.Double),
                             StatusCode=ua.StatusCode(self.status))
                for _ in nodes
            ]
        return [ua.DataValue(ua.Variant(1.0, ua.VariantType.Double)) for _ in nodes]


def _reader(tmp_path, client):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    reader = OpcUaReader(cfg.source)
    reader.client = client
    return reader


def test_read_rows_raises_when_client_is_disconnected(tmp_path):
    reader = _reader(tmp_path, _FakeClient(state=UaClientState.DISCONNECTED))
    with pytest.raises(ConnectionError, match="连接已断开"):
        asyncio.run(reader.read_rows())


def test_read_rows_raises_on_transport_error(tmp_path):
    reader = _reader(tmp_path, _FakeClient(exc=ConnectionError("client is disconnected")))
    with pytest.raises(ConnectionError, match="client is disconnected"):
        asyncio.run(reader.read_rows())


def test_read_rows_raises_on_session_closed_status_error(tmp_path):
    from asyncua.ua.uaerrors import UaStatusCodeError

    reader = _reader(tmp_path, _FakeClient(
        exc=UaStatusCodeError(ua.StatusCodes.BadSessionClosed)))
    with pytest.raises(ConnectionError, match="BadSessionClosed"):
        asyncio.run(reader.read_rows())


def test_read_rows_raises_when_all_points_report_connection_closed(tmp_path):
    reader = _reader(tmp_path, _FakeClient(status=ua.StatusCodes.BadShutdown))
    with pytest.raises(ConnectionError, match="BadShutdown"):
        asyncio.run(reader.read_rows())


def test_read_rows_keeps_config_errors_as_row_anomalies(tmp_path):
    reader = _reader(tmp_path, _FakeClient(status=ua.StatusCodes.BadNodeIdUnknown))
    rows = asyncio.run(reader.read_rows())
    assert len(rows) == 2
    assert "BadNodeIdUnknown" in rows[0]["异常"]


class _TimeReader:
    def __init__(self, value=None, exc=None):
        self.value = value
        self.exc = exc

    async def read_server_time(self):
        if self.exc is not None:
            raise self.exc
        return self.value


def test_clock_sync_propagates_connection_error(tmp_path):
    clock = OpcClock(tmp_path / "opc_clock.json", "opc.tcp://127.0.0.1:1")
    with pytest.raises(ConnectionError, match="client is disconnected"):
        asyncio.run(clock.sync(_TimeReader(exc=ConnectionError("client is disconnected"))))
    assert clock.error == "client is disconnected"


def test_clock_sync_keeps_other_errors_local(tmp_path):
    clock = OpcClock(tmp_path / "opc_clock.json", "opc.tcp://127.0.0.1:1")
    asyncio.run(clock.sync(_TimeReader(exc=RuntimeError("OPC server 未返回 CurrentTime"))))
    assert clock.error == "OPC server 未返回 CurrentTime"


class _FailingReader:
    instances = []

    def __init__(self, source, **kwargs):
        self.closed = 0
        self.connects = 0
        _FailingReader.instances.append(self)

    async def connect(self):
        self.connects += 1

    async def close(self):
        self.closed += 1

    async def read_rows(self):
        raise ConnectionError("client is disconnected")

    async def read_server_time(self):
        return datetime.now(timezone.utc)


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
    def ingest(self, frame, flush=False):
        return None

    def take_new_events(self):
        return []

    def mark_reconnect_gap(self):
        pass


class _StableReader:
    instances = []

    def __init__(self, source, on_connection_lost=None, **kwargs):
        self.closed = 0
        self.connects = 0
        self.on_connection_lost = on_connection_lost
        _StableReader.instances.append(self)

    async def connect(self):
        self.connects += 1

    async def close(self):
        self.closed += 1

    async def read_rows(self):
        return []

    async def read_server_time(self):
        return datetime.now(timezone.utc)


def test_opc_loop_updates_status_when_connection_lost_callback_fires(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0

    _StableReader.instances.clear()
    monkeypatch.setattr(opc_loop, "OpcUaReader", _StableReader)
    monkeypatch.setattr(opc_loop, "OpcClock", _Clock)
    monkeypatch.setattr(opc_loop, "make_recognizer",
                        lambda cfg, enabled=True, numbering=None, db=None: _Recognizer())

    rt = FaceRuntime(face_id="40109", cfg=cfg, db=None, svc=SimpleNamespace())

    async def run(fn, *args):
        return fn(*args)

    async def scenario():
        task = asyncio.create_task(
            opc_loop.opcua_face_loop(rt, None, None, lambda *a, **k: None, run))
        try:
            for _ in range(100):
                await asyncio.sleep(0.02)
                if rt.opc_snapshot().get("connected") and _StableReader.instances:
                    break
            reader = _StableReader.instances[-1]
            assert reader.on_connection_lost is not None
            await reader.on_connection_lost(ConnectionError("client is disconnected"))
            snap = rt.opc_snapshot()
            assert snap.get("connected") is False
            assert "client is disconnected" in str(snap.get("last_error"))
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_opc_loop_marks_disconnected_when_read_fails(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0

    _FailingReader.instances.clear()
    monkeypatch.setattr(opc_loop, "OpcUaReader", _FailingReader)
    monkeypatch.setattr(opc_loop, "OpcClock", _Clock)
    monkeypatch.setattr(opc_loop, "make_recognizer",
                        lambda cfg, enabled=True, numbering=None, db=None: _Recognizer())

    rt = FaceRuntime(face_id="40109", cfg=cfg, db=None, svc=SimpleNamespace())

    async def run(fn, *args):
        return fn(*args)

    async def scenario():
        task = asyncio.create_task(
            opc_loop.opcua_face_loop(rt, None, None, lambda *a, **k: None, run))
        try:
            for _ in range(100):
                await asyncio.sleep(0.02)
                snap = rt.opc_snapshot()
                if not snap.get("connected") and snap.get("last_error"):
                    break
            snap = rt.opc_snapshot()
            assert snap.get("connected") is False
            assert "client is disconnected" in str(snap.get("last_error"))
            assert _FailingReader.instances[-1].closed >= 1
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
