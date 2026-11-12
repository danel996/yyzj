"""OPC UA mock 与内置客户端的最小联通测试。"""
import asyncio
import socket


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def test_mock_server_exposes_string_node_ids(tmp_path):
    asyncio.run(_run(tmp_path))


async def _run(tmp_path):
    from yyzj.config import load_config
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
    cfg = load_config(faces_dir=tmp_path).for_face("m")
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
