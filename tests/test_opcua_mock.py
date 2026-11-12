"""OPC UA mock 与内置客户端的最小联通测试。"""
import asyncio
import socket


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _load(faces_dir):
    """测试工作区放到临时目录，避免写到仓库的 var/faces。"""
    from pathlib import Path

    from yyzj.config import load_config

    return load_config(faces_dir=faces_dir,
                       overrides={"paths": {"workspaces_dir": str(Path(faces_dir) / "_var")}})


def test_history_replay_reads_standard_wide_table(tmp_path):
    import pandas as pd

    from yyzj.ingest.mock_opcua import HistoryReplay

    history = tmp_path / "history.xlsx"
    pd.DataFrame([
        ["相对刀数", "推进距离/m", "进刀时间", "1#", "2#"],
        [1, 0.865, "2025-11-07 02:00:00", 30.0, 31.0],
        [2, 1.73, "2025-11-07 03:00:00", 32.0, None],
    ]).to_excel(history, header=False, index=False)
    profile = tmp_path / "r.toml"
    profile.write_text(f'''
id = "r"
n_supports = 2
step_m = 0.865
history_xlsx = "{history.as_posix()}"
[source]
type = "opcua"
url = "opc.tcp://127.0.0.1:1"
index_start = 1
index_end = 2
points = ["左前立柱压力", "右前立柱压力"]
[recognizer]
model = "models/activity/alz/pressure_activity_model.joblib"
state = "s.json"
''', encoding="utf-8")
    cfg = _load(tmp_path).for_face("r")
    replay = HistoryReplay(cfg)
    assert replay.total == 2
    first = replay.next()
    assert first["cut_no"] == 1
    assert first["values"] == [30.0, 31.0]
    second = replay.next()
    assert second["cut_no"] == 2
    assert second["values"] == [32.0, None]
    assert replay.next() is None


def test_mock_server_exposes_string_node_ids(tmp_path):
    asyncio.run(_run(tmp_path))


async def _run(tmp_path):
    from yyzj.ingest.mock_opcua import serve
    from yyzj.ingest.opcua.client import OpcUaReader

    port = _free_port()
    profile = tmp_path / "m.toml"
    profile.write_text(f'''
id = "m"
n_supports = 2
step_m = 1.0
history_xlsx = "datas/none.xlsx"
[source]
type = "opcua"
url = "opc.tcp://127.0.0.1:{port}"
namespace_index = 2
node_id_mode = "string"
node_id_template = "ns={{namespace}};s=shields/{{index}}/sensor/{{point_id}}"
index_start = 1
index_end = 2
points = ["左前立柱压力", "右前立柱压力"]
refresh_seconds = 1
tag = "mock"
[source.point_ids]
"左前立柱压力" = "left_pressure1"
"右前立柱压力" = "right_pressure1"
[recognizer]
model = "m.joblib"
state = "s.json"
''', encoding="utf-8")
    cfg = _load(tmp_path).for_face("m")
    task = asyncio.create_task(serve(cfg, 0.2, 2, port, "normal", 1))
    try:
        await asyncio.sleep(0.8)
        reader = OpcUaReader(cfg.source)
        await reader.connect()
        rows = await reader.read_rows()
        await reader.close()
        assert len(rows) == 2
        assert set(rows[0]) >= {"采集时间", "支架编号", "左前立柱压力", "右前立柱压力"}
        assert rows[0]["左前立柱压力"] is not None
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
