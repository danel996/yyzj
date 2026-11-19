"""独立 OPC UA mock：40086 演示面，按真实历史数据逐刀回放（默认 40086 端口）。

40086 是 mock 演示面，数据取自现场 40108 总表；与现场 40108 面编号、配置和进程相互独立。
默认等待 serve 的开始指令（大屏进入演示面后自动发送），收到后才开始回放；每刀默认
保持 10 秒，放完保持最后一帧，不循环、不退出。重新演示时 serve 写 ``demo/reset``，
mock 清空回放并回到 waiting，不需要重启窗口。也可用 ``--start-cut`` 跳过等待独立调试。

与 40109 的 ``yyzj.ingest.mock_opcua`` 独立：不 import 旧模块、不读配置库
（``ConfigStore`` / ``config/yyzj.db``）、不调用 serve API。

设计约束：
- **只回放真实值**：不造数据、不加噪声、不做随机游走、不插值；
- 数据来自 ``datas/40086mock_1001-1025刀.xlsx``（原 40108 总表第 1001–1025 刀）；
  前 1000 刀作为 40086 面的历史数据，由 ``scripts/split_40086.py`` 拆出；
- 地址空间与现场一致：``Objects/Alz液压支架/<1-221>/传感器/{左前,右前立柱压力}``；
- 点位值以 String 暴露并写入当前墙钟 SourceTimestamp；业务时间由 serve 的
  ``demo_pace`` 按面的 ``demo_cut_seconds`` 和历史刀间隔统一推算，mock 不重复加速；
- 原表只有左前立柱一路，右前立柱复用左前值，不人为增加偏移；
- 可写节点 ``demo/start_cut`` / ``demo/hold_seconds`` 接收 serve 开始指令；
  只读节点 ``demo/cut_index`` / ``demo/state`` 供核对进度。

启动：
    opcua_mock_server_40086.bat
    opcua_mock_server_40086.bat --start-cut 1001 --hold-seconds 5
"""
from __future__ import annotations

import argparse
import asyncio
import math
import time
from datetime import datetime, timezone

from asyncua import Server, ua

from yyzj.config import Config, FaceCfg, SourceCfg
from yyzj.core import data as core_data

# 与现场契约一致的地址空间根/分组。
ROOT_NAME = "Alz液压支架"
GROUP_NAME = "传感器"

FACE_ID = "40086"
FACE_NAME = "40086"
N_SUPPORTS = 221
STEP_M = 1.0
SUPPORT_SPACING_M = 1.75
FACE_LENGTH_M = 386.75
NAMESPACE_INDEX = 2
NODE_ID_TEMPLATE = "ns={namespace};s=shields/{index}/sensor/{point_id}"
POINTS = ("左前立柱压力", "右前立柱压力")
POINT_IDS = {"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"}

DEMO_HOST = "127.0.0.1"
DEMO_PORT = 40086
# 回放数据：原 40108 总表第 1001–1025 刀（真实压力值），面编号用 40086 避免冲突。
DATA_XLSX = "datas/40086mock_1001-1025刀.xlsx"
# 等待 serve 指令时若没有有效的 hold_seconds，使用的默认每刀保持秒数。
HOLD_SECONDS = 10.0

# demo 节点：cut_index/state 只读；start_cut/hold_seconds 可写（serve 开始指令）。
CUT_INDEX_NODE = "demo/cut_index"
STATE_NODE = "demo/state"
START_CUT_NODE = "demo/start_cut"
HOLD_SECONDS_NODE = "demo/hold_seconds"
RESET_NODE = "demo/reset"


class CutReplay:
    """按刀回放真实历史：每次 ``next()`` 返回下一刀的各支架压力（原样，不加工）。"""

    def __init__(self, cfg: Config, data: str | None = None,
                 start_cut: int | None = None):
        path = cfg.path(data or DATA_XLSX)
        table, _ = core_data.load_history_file(
            path,
            n_supports=int(cfg.face.n_supports),
            support_spacing_m=cfg.face.support_spacing_m,
        )
        self.n = int(cfg.face.n_supports)
        if not len(table):
            raise ValueError("回放数据为空，无法生成压力数据")
        if table.values.shape[1] != self.n:
            raise ValueError(
                f"回放数据支架列数 {table.values.shape[1]} 与 n_supports={self.n} 不一致")
        cut_nos = [int(x) for x in table.cut_no]
        if cut_nos != list(range(cut_nos[0], cut_nos[0] + len(cut_nos))):
            raise ValueError("回放数据刀号不连续，拒绝启动")
        self.table = table
        self.total = len(table)
        self.position = 0
        if start_cut is not None:
            self.seek(start_cut)

    def seek(self, start_cut: int) -> None:
        """定位到原表第 start_cut 刀；不在回放数据范围内时报错。"""
        first, last = int(self.table.cut_no[0]), int(self.table.cut_no[-1])
        matches = [i for i, no in enumerate(self.table.cut_no) if int(no) == int(start_cut)]
        if not matches:
            raise ValueError(f"起始刀 {start_cut} 不在回放数据范围内（{first}–{last}）")
        self.position = matches[0]

    @property
    def remaining(self) -> int:
        return self.total - self.position

    def rewind(self) -> None:
        """重新演示：回到第一刀。"""
        self.position = 0

    def next(self) -> tuple[list, dict] | None:
        """返回 (左前压力数组, 原表信息)；发完返回 None。无效读数用 None 表示。"""
        if self.position >= self.total:
            return None
        i = self.position
        self.position += 1
        row = self.table.values[i]
        left = [None if not math.isfinite(float(v)) else float(v) for v in row]
        info = {"cut_no": int(self.table.cut_no[i]),
                "distance_m": float(self.table.distance_m[i]),
                "cut_time": str(self.table.cut_time[i])}
        return left, info


def _display_name(index: int, point: str) -> str:
    return f"{ROOT_NAME}/{index}/{GROUP_NAME}/{point}"


async def _set_display_name(node, text: str) -> None:
    await node.write_attribute(
        ua.AttributeIds.DisplayName,
        ua.DataValue(ua.Variant(ua.LocalizedText(text), ua.VariantType.LocalizedText)),
    )


def _value_text(value) -> str:
    return "-" if value is None else str(value)


def _print_table(rows: list[dict], *, limit: int | None) -> None:
    """按 UaExpert 的 Data Access View 形态打印一行一个点位。"""
    head = (f"{'NodeId':<46} {'DisplayName':<38} {'Value':>7} "
            f"{'DataType':<9} SourceTimestamp")
    print(head, flush=True)
    print("-" * len(head), flush=True)
    shown = rows if limit is None else rows[:limit]
    for row in shown:
        print(f"{row['node_id']:<46} {row['display_name']:<38} {row['value']:>7} "
              f"{row['datatype']:<9} {row['timestamp']}", flush=True)
    if len(shown) < len(rows):
        print(f"... 另有 {len(rows) - len(shown)} 个点位（--print-all 可全部打印）",
              flush=True)


async def _write_frame(variables, indices, points, left, stamp) -> None:
    """把一帧压力写到所有支架点位；None 以 "-1" 暴露（无效读数）。右前与左前相同。"""
    for i, index in enumerate(indices):
        value = left[i] if i < len(left) else None
        text = "-1" if value is None else str(value)
        for point in points:
            node = variables[index].get(point)
            if node is None:
                continue
            await node.write_value(ua.DataValue(
                ua.Variant(text, ua.VariantType.String),
                SourceTimestamp=stamp))


async def _set_state(node, state: str) -> None:
    await node.write_value(ua.DataValue(ua.Variant(state, ua.VariantType.String)))


async def _take_reset(reset_node, seen: dict) -> bool:
    """复位节点是递增计数器：值变化一次算一次请求，避免布尔脉冲漏读。"""
    value = int(await reset_node.read_value() or 0)
    if value == seen["value"]:
        return False
    seen["value"] = value
    return True


async def _sleep_with_reset(seconds: float, reset_node, seen: dict) -> bool:
    """按 0.2 秒切片等待；期间收到复位返回 True。"""
    deadline = time.monotonic() + max(0.0, float(seconds))
    while True:
        if await _take_reset(reset_node, seen):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(0.2, remaining))


async def _wait_for_start(replay: "CutReplay", start_node, hold_node, state_node,
                          default_hold: float, reset_node, reset_seen,
                          on_reset) -> float:
    """等待 serve 的开始指令；返回出刀间隔（秒）。

    起始刀不在回放范围内时保持等待并报 out_of_range；之后写入合法起始刀即可开始。
    等待期间收到 demo/reset 时调用 on_reset 并继续等待。
    """
    first, last = int(replay.table.cut_no[0]), int(replay.table.cut_no[-1])
    reported = None
    while True:
        if await _take_reset(reset_node, reset_seen):
            reported = None
            await on_reset()
            print("[mock40086] 收到复位指令：回到 waiting，等待新的开始指令", flush=True)
            continue
        wanted = int(await start_node.read_value() or 0)
        if wanted > 0:
            if first <= wanted <= last:
                replay.seek(wanted)
                hold = float(await hold_node.read_value() or 0.0)
                return max(0.05, hold if hold > 0 else default_hold)
            if reported != wanted:
                reported = wanted
                await _set_state(state_node, "out_of_range")
                print(f"[mock40086] 收到开始指令：起始刀 {wanted} 不在回放范围 {first}–{last}，"
                      "继续等待", flush=True)
        await asyncio.sleep(0.2)


def demo_config(port: int = DEMO_PORT, host: str = DEMO_HOST) -> Config:
    """固定 40086 演示配置；不读取配置库，也不依赖项目运行态。"""
    cfg = Config()
    cfg.face = FaceCfg(
        id=FACE_ID, name=FACE_NAME, n_supports=N_SUPPORTS, step_m=STEP_M,
        support_spacing_m=SUPPORT_SPACING_M, face_length_m=FACE_LENGTH_M,
    )
    cfg.source = SourceCfg(
        type="opcua", url=f"opc.tcp://{host}:{port}",
        namespace_index=NAMESPACE_INDEX, node_id_mode="string",
        node_id_template=NODE_ID_TEMPLATE,
        index_start=1, index_end=N_SUPPORTS, index_step=1,
        points=list(POINTS), point_ids=dict(POINT_IDS),
        refresh_seconds=1.0, tag="mock",
    )
    return cfg


async def serve(cfg: Config, port: int, host: str = DEMO_HOST, *,
                data: str | None = None, start_cut: int | None = None,
                hold_seconds: float = HOLD_SECONDS, print_all: bool = False) -> None:
    """默认等待 serve 开始指令；给定 start_cut 时跳过等待，直接从该刀回放。"""
    source = cfg.source
    start = int(source.index_start)
    end = int(source.index_end)
    step = max(1, int(source.index_step or 1))
    indices = list(range(start, end + 1, step))
    if not indices:
        raise ValueError("支架范围为空，无法启动 mock")
    if len(indices) != N_SUPPORTS:
        raise ValueError(f"支架范围实际 {len(indices)} 个，与 40086 面的 {N_SUPPORTS} 架不一致")

    # 先加载并校验数据，缺文件/空表/支架列数不符时在搭建地址空间前就明确失败。
    replay = CutReplay(cfg, data=data, start_cut=start_cut)
    hold = max(0.05, float(hold_seconds))
    first_cut = int(replay.table.cut_no[replay.position])
    last_cut = int(replay.table.cut_no[-1])

    points = [str(p) for p in source.points]
    endpoint = f"opc.tcp://{host}:{port}"

    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_server_name(f"yyzj-mock-{FACE_ID}")

    ns = 0
    while ns < int(source.namespace_index):
        ns = await server.register_namespace(f"urn:yyzj:mock40086:{ns}")
    if ns != int(source.namespace_index):
        raise RuntimeError(f"无法创建 namespace={source.namespace_index}，当前为 {ns}")

    root = await server.nodes.objects.add_object(
        ua.NodeId(ROOT_NAME, ns), ua.QualifiedName(ROOT_NAME, ns))

    point_ids = {str(k): str(v) for k, v in (source.point_ids or {}).items()}
    variables: dict[int, dict[str, object]] = {}
    table_rows: list[dict] = []
    for index in indices:
        obj = await root.add_object(
            ua.NodeId(f"shields/{index}", ns), ua.QualifiedName(str(index), ns))
        group = await obj.add_object(
            ua.NodeId(f"shields/{index}/sensor", ns), ua.QualifiedName(GROUP_NAME, ns))
        variables[index] = {}
        for point in points:
            point_id = point_ids.get(point, point)
            node_id = str(source.node_id_template).format(
                namespace=ns, index=index, index_num=index, point=point,
                point_id=point_id)
            # 模板形如 ns=2;s=shields/1/sensor/left_pressure1；
            # asyncua 的 NodeId 需要 identifier 本体，不能再带 ns=..;s= 前缀。
            identifier = node_id.split(";s=", 1)[1] if ";s=" in node_id else node_id
            node = await group.add_variable(
                ua.NodeId(identifier, ns), ua.QualifiedName(point, ns),
                ua.Variant("-1", ua.VariantType.String))
            await _set_display_name(node, _display_name(index, point))
            variables[index][point] = node
            table_rows.append({"node_id": node_id, "display_name": _display_name(index, point),
                               "point": point, "index": index})

    # cut_index/state 只读；start_cut/hold_seconds 可写，供 serve 发送开始指令。
    demo_obj = await server.nodes.objects.add_object(
        ua.NodeId("demo", ns), ua.QualifiedName("demo", ns))
    cut_index_node = await demo_obj.add_variable(
        ua.NodeId(CUT_INDEX_NODE, ns), ua.QualifiedName("cut_index", ns),
        ua.Variant(0, ua.VariantType.Int32))
    state_node = await demo_obj.add_variable(
        ua.NodeId(STATE_NODE, ns), ua.QualifiedName("state", ns),
        ua.Variant("waiting", ua.VariantType.String))
    start_node = await demo_obj.add_variable(
        ua.NodeId(START_CUT_NODE, ns), ua.QualifiedName("start_cut", ns),
        ua.Variant(0, ua.VariantType.Int32))
    hold_node = await demo_obj.add_variable(
        ua.NodeId(HOLD_SECONDS_NODE, ns), ua.QualifiedName("hold_seconds", ns),
        ua.Variant(0.0, ua.VariantType.Double))
    reset_node = await demo_obj.add_variable(
        ua.NodeId(RESET_NODE, ns), ua.QualifiedName("reset", ns),
        ua.Variant(0, ua.VariantType.Int32))
    await start_node.set_writable()
    await hold_node.set_writable()
    await reset_node.set_writable()

    await server.start()
    print(f"[mock40086] endpoint={endpoint} ns={ns} supports={start}..{end} "
          f"points={len(points)} 数据={data or DATA_XLSX}", flush=True)
    print("[mock40086] 独立运行：不读配置库；只回放真实数据，右前立柱压力与左前相同；"
          "Ctrl+C 停止。", flush=True)

    async def set_waiting() -> None:
        """复位到“等待开始”：清空回放、压力 -1、刀号 0，并清掉旧的开始指令。"""
        replay.rewind()
        await _write_frame(variables, indices, points, [None] * len(indices),
                           datetime.now(timezone.utc))
        await cut_index_node.write_value(ua.DataValue(
            ua.Variant(0, ua.VariantType.Int32)))
        await _set_state(state_node, "waiting")
        await start_node.write_value(ua.DataValue(
            ua.Variant(0, ua.VariantType.Int32)))
        await hold_node.write_value(ua.DataValue(
            ua.Variant(0.0, ua.VariantType.Double)))

    reset_seen = {"value": int(await reset_node.read_value() or 0)}
    try:
        while True:
            if start_cut is not None:
                start_cut = None
            else:
                await set_waiting()
                print("[mock40086] 等待 serve 的开始指令（大屏进入演示面后自动发送）；"
                      "所有点位暂为 -1，不出刀。", flush=True)
                hold = await _wait_for_start(
                    replay, start_node, hold_node, state_node, hold,
                    reset_node, reset_seen, set_waiting)
                print(f"[mock40086] 收到开始指令：从原表第 "
                      f"{int(replay.table.cut_no[replay.position])} 刀开始，"
                      f"每刀保持 {hold:g} 秒。", flush=True)

            await _set_state(state_node, "running")
            print(f"[mock40086] 回放中：共 {replay.remaining} 刀，每刀保持 {hold:g} 秒，"
                  "放完保持最后一帧。", flush=True)

            reset_requested = False
            while True:
                item = replay.next()
                if item is None:
                    await _set_state(state_node, "finished")
                    print("[mock40086] 回放完毕：保持最后一帧，不循环；"
                          "收到重新演示指令后回到等待（Ctrl+C 停止）", flush=True)
                    while not await _take_reset(reset_node, reset_seen):
                        await asyncio.sleep(0.2)
                    await set_waiting()
                    reset_requested = True
                    break
                left, info = item
                stamp = datetime.now(timezone.utc)
                stamp_text = stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S")
                await _write_frame(variables, indices, points, left, stamp)
                await cut_index_node.write_value(ua.DataValue(
                    ua.Variant(int(info["cut_no"]), ua.VariantType.Int32),
                    SourceTimestamp=stamp))
                print(f"[mock40086] 原表第 {info['cut_no']} 刀 | {stamp_text} | "
                      f"原表推进 {info['distance_m']:.3f} m | "
                      f"原表进刀时间 {info['cut_time']}", flush=True)
                left_by_index = {index: left[i] if i < len(left) else None
                                 for i, index in enumerate(indices)}
                rows = []
                for row in table_rows:
                    value = left_by_index.get(row["index"])
                    rows.append({**row, "value": _value_text(value),
                                 "datatype": "String", "timestamp": stamp_text})
                _print_table(rows, limit=None if print_all else min(len(rows), 6))
                if await _sleep_with_reset(hold, reset_node, reset_seen):
                    await set_waiting()
                    reset_requested = True
                    break
            if reset_requested:
                start_cut = None
                continue
    finally:
        await server.stop()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="独立 OPC UA mock：40086 演示面，逐刀回放 40108 数据；默认等待 serve 开始指令")
    ap.add_argument("--port", type=int, default=None, help=f"监听端口；默认 {DEMO_PORT}")
    ap.add_argument("--host", default=DEMO_HOST,
                    help="监听/宣告地址；需要其他机器连接时用 0.0.0.0")
    ap.add_argument("--data", default=None, help=f"回放数据 xlsx（宽表）；默认 {DATA_XLSX}")
    ap.add_argument("--start-cut", type=int, default=None,
                    help="跳过等待，直接从指定刀回放（独立调试）；缺省等待 serve 开始指令")
    ap.add_argument("--hold-seconds", type=float, default=None,
                    help=f"跳过等待时每刀保持的秒数；默认 {HOLD_SECONDS:g}；"
                         "等待模式下以 serve 的 hold_seconds 为准")
    ap.add_argument("--print-all", action="store_true", help="打印全部支架点位（默认只打前 6 行）")
    args = ap.parse_args(argv)

    try:
        port = int(args.port if args.port is not None else DEMO_PORT)
        hold = float(args.hold_seconds if args.hold_seconds is not None else HOLD_SECONDS)
        cfg = demo_config(port, args.host)
        asyncio.run(serve(cfg, port, args.host, data=args.data,
                          start_cut=args.start_cut, hold_seconds=hold,
                          print_all=bool(args.print_all)))
    except KeyboardInterrupt:
        print("[mock40086] 已停止", flush=True)
    except Exception as exc:  # 缺文件/数据不匹配等启动期错误
        print(f"[mock40086] 启动失败：{exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
