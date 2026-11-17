"""OPC UA mock：固定回放 40109 历史逐刀表，用于本地链路/格式验证。

只保留两个启动参数：--port / --host。
数据、支架数、点位、地址空间和类型全部固定为 40109 的现场形态：
    opcua_mock_server.bat
    opcua_mock_server.bat --port 4891
"""
from __future__ import annotations

import argparse
import asyncio
import math

import numpy as np
from asyncua import Server, ua

from yyzj.config import Config, FaceCfg, SourceCfg
from yyzj.core import data as core_data

# 与现场 UaExpert 截图一致的地址空间根/分组。
ROOT_NAME = "Alz液压支架"
GROUP_NAME = "传感器"

DEMO_PORT = 4890
# mock 固定 1 秒/刀，仅为本地测试加速；不代表现场 60 秒刷新周期。
MOCK_INTERVAL = 1.0


class HistoryReplay:
    """把 40109 历史逐刀表按顺序写到 OPC UA 点位。

    历史宽表只有每支架一个压力值；右前压力按确定性的小幅偏移生成，
    保证左右两路不相等，同时保持回放结果可复现。
    """

    def __init__(self, cfg: Config):
        tb = core_data.load_history(cfg)
        self.total = len(tb)
        self.n = int(cfg.face.n_supports)
        if not self.total:
            raise ValueError(f"工作面 {cfg.face.id} 的历史表为空，无法回放")
        if tb.values.shape[1] != self.n:
            raise ValueError(
                f"历史表支架列数 {tb.values.shape[1]} 与 n_supports={self.n} 不一致，无法回放")
        self.cut_no = [int(x) for x in tb.cut_no]
        self.distance = [float(x) for x in tb.distance_m]
        self.times = list(tb.cut_time)
        self.values = tb.values
        self.index = 0

    @staticmethod
    def _right_value(value: float | None, index: int) -> float | None:
        if value is None or value <= 0:
            return value
        return round(max(8.0, min(58.0, value - 1.1 + 0.6 * math.sin(index / 3.0))), 1)

    def next(self) -> dict | None:
        if self.index >= self.total:
            return None
        i = self.index
        self.index += 1
        row = self.values[i]
        left = [None if not np.isfinite(v) else float(v) for v in row]
        right = [self._right_value(v, j) for j, v in enumerate(left)]
        return {"cut_no": self.cut_no[i], "distance_m": self.distance[i],
                "cut_time": self.times[i], "values": left, "right": right}


def _node_points(source: SourceCfg) -> list[tuple[str, str]]:
    """返回要创建的 (点位中文名, NodeId 后缀) 列表。"""
    point_ids = {str(k): str(v) for k, v in (source.point_ids or {}).items()}
    return [(str(point), point_ids.get(str(point), str(point)))
            for point in source.points]


def _display_name(index: int, point: str) -> str:
    return f"{ROOT_NAME}/{index}/{GROUP_NAME}/{point}"


async def _set_display_name(node, text: str) -> None:
    await node.write_attribute(
        ua.AttributeIds.DisplayName,
        ua.DataValue(ua.Variant(ua.LocalizedText(text), ua.VariantType.LocalizedText)),
    )


async def serve(cfg: Config, port: int, host: str = "127.0.0.1") -> None:
    source = cfg.source
    start = int(source.index_start)
    end = int(source.index_end)
    step = max(1, int(source.index_step or 1))
    indices = list(range(start, end + 1, step))
    if not indices:
        raise ValueError("支架范围为空，无法启动 mock")

    points = [str(p) for p in source.points]
    node_points = _node_points(source)
    endpoint = f"opc.tcp://{host}:{port}"

    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_server_name(f"yyzj-mock-{cfg.face.id}")

    ns = 0
    while ns < int(source.namespace_index):
        ns = await server.register_namespace(f"urn:yyzj:mock:{ns}")
    if ns != int(source.namespace_index):
        raise RuntimeError(f"无法创建 namespace={source.namespace_index}，当前为 {ns}")

    # 与现场截图一致的树：Objects / Alz液压支架 / <支架> / 传感器 / <点位>
    root = await server.nodes.objects.add_object(
        ua.NodeId(ROOT_NAME, ns), ua.QualifiedName(ROOT_NAME, ns))

    variables: dict[int, dict[str, object]] = {}
    for index in indices:
        obj = await root.add_object(
            ua.NodeId(f"shields/{index}", ns), ua.QualifiedName(str(index), ns))
        group = await obj.add_object(
            ua.NodeId(f"shields/{index}/sensor", ns), ua.QualifiedName(GROUP_NAME, ns))
        variables[index] = {}
        for point, point_id in node_points:
            node_id = str(source.node_id_template).format(
                namespace=ns, index=index, index_num=index, point=point,
                point_id=point_id)
            # 模板通常形如 ns=2;s=shields/1/sensor/left_pressure1；
            # asyncua 的 NodeId 需要 identifier 本体，不能再带 ns=..;s= 前缀。
            identifier = node_id.split(";s=", 1)[1] if ";s=" in node_id else node_id
            node = await group.add_variable(
                ua.NodeId(identifier, ns), ua.QualifiedName(point, ns),
                ua.Variant("0", ua.VariantType.String))
            await _set_display_name(node, _display_name(index, point))
            variables[index][point] = node

    replay = HistoryReplay(cfg)
    await server.start()
    print(f"[mock] face={cfg.face.id} endpoint={endpoint} ns={ns} "
          f"supports={start}..{end} interval={MOCK_INTERVAL:.0f}s "
          f"replay={replay.total} rows points={len(node_points)}", flush=True)
    print(f"[mock] 固定 {MOCK_INTERVAL:.0f} 秒/刀，约 "
          f"{replay.total * MOCK_INTERVAL / 60:.0f} 分钟回放完；仅用于本地测试", flush=True)
    try:
        while True:
            cut = replay.next()
            if cut is None:
                print(f"[mock] 历史回放完成：{replay.total} 刀", flush=True)
                break
            values = cut["values"]
            right_values = cut["right"] or values
            series = {points[0]: values}
            if len(points) > 1:
                series[points[1]] = right_values
            for i, index in enumerate(indices):
                for point in points:
                    arr = series.get(point, values)
                    v = arr[i] if i < len(arr) else None
                    node = variables[index].get(point)
                    if node is None:
                        continue
                    await node.write_value(ua.Variant(
                        "-1" if v is None else str(v), ua.VariantType.String))
            print(f"[mock] 第 {cut['cut_no']} 刀 {cut['distance_m']:.3f} m {cut['cut_time']}",
                  flush=True)
            await asyncio.sleep(MOCK_INTERVAL)
    finally:
        await server.stop()


def _mock_source(url: str, n_supports: int) -> SourceCfg:
    return SourceCfg(
        type="opcua", url=url,
        namespace_index=2, index_start=1, index_end=int(n_supports), index_step=1,
        points=["左前立柱压力", "右前立柱压力"],
        point_ids={"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"},
        refresh_seconds=MOCK_INTERVAL, tag="mock",
    )


def demo_config(port: int) -> Config:
    """固定 40109 演示配置。"""
    cfg = Config()
    cfg.face = FaceCfg(
        id="40109", name="40109", n_supports=172, step_m=0.865,
        support_spacing_m=1.75, face_length_m=301.0,
        history_xlsx="datas/40109总推进距离矿压数据.xlsx",
    )
    cfg.source = _mock_source(f"opc.tcp://127.0.0.1:{port}", cfg.face.n_supports)
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="OPC UA mock：固定回放 40109 历史数据")
    ap.add_argument("--port", type=int, default=DEMO_PORT, help="监听端口；默认 4890")
    ap.add_argument("--host", default="127.0.0.1",
                    help="监听/宣告地址；需要其他机器连接时用 0.0.0.0")
    args = ap.parse_args(argv)

    try:
        asyncio.run(serve(demo_config(args.port), args.port, args.host))
    except KeyboardInterrupt:
        pass
    except ValueError as exc:
        print(f"[mock] 启动失败：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
