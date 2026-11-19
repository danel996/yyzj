"""OPC UA mock：按真实历史数据逐刀回放，供 40109 演示与联调。

设计约束（见 docs/仿真节奏与演示配置.md）：
- **只回放真实值**：不造数据、不加噪声、不做随机游走、不插入人造卸载脉冲；
- 数据来自 `datas/40109mock_401-422刀.xlsx`（原 40109 总表的第 401–422 刀，前 400 刀已作为
  历史数据导入）；每刀整体写入一次，保持一个出刀间隔后换下一刀；
  发完后**不退出**，保持最后一帧（大屏仍显示已连接，不会再出新刀）；
- **mock 与系统始终独立**：不读配置库、不要求先新建工作面，两者的对齐靠人工约定；
- **默认先等待**：启动后所有压力点位写 -1（无效读数）、`demo/cut_index`=0，等项目侧发开始指令：
  项目侧写可写节点 `demo/start_cut`（从原表第几刀开始）和 `demo/hold_seconds`（出刀间隔），
  mock 才开始回放；已在回放/已放完时再收到开始指令一律忽略；重新演示写 `demo/reset`，
  mock 清空回放并回到 waiting（不需要重启 mock）；
  起始刀不在回放范围内时保持等待，`demo/state` 报 out_of_range；
- 命令行 `--start-cut` 跳过等待，直接从该刀开始放（独立调试）；
- 压力点位不含刀号/推进距离：刀号与距离由项目侧识别器 + 锚点决定；
  只读节点 `demo/cut_index`（当前帧的原表刀号）只供项目侧核对 mock 进度，不参与编号；
  只读节点 `demo/state` 报告 mock 状态；
- 点位值以 String 暴露（与现场一致），并写入 SourceTimestamp（UaExpert 可对照）；
- 原表只有“左前立柱压力”一路，右前立柱压力与左前相同（平台要求两个点位都存在）。

启动：
    opcua_mock_server_40109.bat                    # 等待项目侧的开始指令
    opcua_mock_server_40109.bat --start-cut 401    # 跳过等待，立即从原表第 401 刀开始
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
from yyzj.ingest import demo_pace

# 与现场 UaExpert 截图一致的地址空间根/分组。
ROOT_NAME = "Alz液压支架"
GROUP_NAME = "传感器"

DEMO_PORT = 40109
# 项目侧对 mock 面的轮询间隔（秒）；仅为本地测试加速，不代表现场 60 秒刷新周期。
MOCK_INTERVAL = 1.0
# 回放数据：原 40109 总表的后半部分（真实压力值）。
DATA_XLSX = "datas/40109mock_401-422刀.xlsx"
# 每刀保持多少秒；项目侧需要连续两次读到同一帧才确认新刀，所以至少是轮询间隔的 3 倍。
HOLD_SECONDS = 10.0


class CutReplay:
    """按刀回放真实历史：每次 ``next()`` 返回下一刀的各支架压力（原样，不加工）。"""

    def __init__(self, cfg: Config, data: str | None = None, start_cut: int | None = None):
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
        self.table = table
        self.total = len(table)
        self.position = 0
        # 面已越过回放数据末刀（演示已放完）：只重放最后一帧，它与面库末刀相同，不会再出新刀
        self.exhausted = False
        if start_cut is not None:
            self.seek(start_cut)

    def seek(self, start_cut: int) -> None:
        """定位到原表第 start_cut 刀；越过末刀则只重放最后一帧，早于首刀报错。"""
        first, last = int(self.table.cut_no[0]), int(self.table.cut_no[-1])
        matches = [i for i, no in enumerate(self.table.cut_no) if int(no) == int(start_cut)]
        if matches:
            self.position = matches[0]
        elif int(start_cut) > last:
            self.position = self.total - 1
            self.exhausted = True
        else:
            raise ValueError(f"起始刀 {start_cut} 不在回放数据范围内（{first}–{last}）")

    @property
    def remaining(self) -> int:
        return self.total - self.position

    def rewind(self) -> None:
        """重新演示：回到第一刀，并清掉“已越过末刀”的标记。"""
        self.position = 0
        self.exhausted = False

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
    """把一帧压力写到所有支架点位；None 以 "-1" 暴露（无效读数）。右前与左前相同，不造值。"""
    series = {points[0]: left}
    if len(points) > 1:
        series[points[1]] = left
    for i, index in enumerate(indices):
        for point in points:
            arr = series.get(point, left)
            value = arr[i] if i < len(arr) else None
            node = variables[index].get(point)
            if node is None:
                continue
            await node.write_value(ua.DataValue(
                ua.Variant("-1" if value is None else str(value), ua.VariantType.String),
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
    """等待项目侧的开始指令；返回出刀间隔（秒）。

    起始刀不在回放范围内时保持等待并报 out_of_range；之后写入合法起始刀即可开始。
    等待期间收到 demo/reset 时调用 on_reset 并继续等待。
    """
    first, last = int(replay.table.cut_no[0]), int(replay.table.cut_no[-1])
    reported = None
    while True:
        if await _take_reset(reset_node, reset_seen):
            reported = None
            await on_reset()
            print("[mock] 收到复位指令：回到 waiting，等待新的开始指令", flush=True)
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
                print(f"[mock] 收到开始指令：起始刀 {wanted} 不在回放范围 {first}–{last}，继续等待",
                      flush=True)
        await asyncio.sleep(0.2)


async def serve(cfg: Config, port: int, host: str = "127.0.0.1", *,
                data: str | None = None, start_cut: int | None = None,
                hold_seconds: float = HOLD_SECONDS, print_all: bool = False) -> None:
    """start_cut 为 None：先等待项目侧的开始指令；给定：跳过等待，直接从该刀开始。"""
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
    table_rows: list[dict] = []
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
                ua.Variant("-1", ua.VariantType.String))
            await _set_display_name(node, _display_name(index, point))
            variables[index][point] = node
            table_rows.append({"node_id": node_id, "display_name": _display_name(index, point),
                               "point": point, "index": index})

    # demo 节点：cut_index/state 只读（项目侧据此核对进度、显示状态）；
    # start_cut/hold_seconds 可写（项目侧的开始指令）
    demo_obj = await server.nodes.objects.add_object(
        ua.NodeId("demo", ns), ua.QualifiedName("demo", ns))
    cut_index_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.CUT_INDEX_NODE, ns), ua.QualifiedName("cut_index", ns),
        ua.Variant(0, ua.VariantType.Int32))
    state_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.STATE_NODE, ns), ua.QualifiedName("state", ns),
        ua.Variant("waiting", ua.VariantType.String))
    start_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.START_CUT_NODE, ns), ua.QualifiedName("start_cut", ns),
        ua.Variant(0, ua.VariantType.Int32))
    hold_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.HOLD_SECONDS_NODE, ns), ua.QualifiedName("hold_seconds", ns),
        ua.Variant(0.0, ua.VariantType.Double))
    reset_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.RESET_NODE, ns), ua.QualifiedName("reset", ns),
        ua.Variant(0, ua.VariantType.Int32))
    await start_node.set_writable()
    await hold_node.set_writable()
    await reset_node.set_writable()

    replay = CutReplay(cfg, data=data, start_cut=start_cut)
    await server.start()
    print(f"[mock] endpoint={endpoint} ns={ns} supports={start}..{end} "
          f"points={len(node_points)} 数据={data or DATA_XLSX}", flush=True)
    print("[mock] 只回放真实数据；右前立柱压力与左前相同（原表只有左前一路）；"
          "压力点位不含刀号/推进距离，编号以项目侧识别器与锚点为准；Ctrl+C 停止。", flush=True)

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
    hold = max(0.05, float(hold_seconds))
    try:
        while True:
            if start_cut is not None:
                if replay.exhausted:
                    print("[mock] 起始刀已越过回放数据末刀：只保持最后一帧，不会再出新刀。",
                          flush=True)
                start_cut = None
            else:
                await set_waiting()
                print("[mock] 等待项目侧的开始指令（大屏进入演示工作面后自动发送）；"
                      "所有点位暂为 -1，不出刀。", flush=True)
                hold = await _wait_for_start(
                    replay, start_node, hold_node, state_node, hold,
                    reset_node, reset_seen, set_waiting)
                print(f"[mock] 收到开始指令：从原表第 "
                      f"{int(replay.table.cut_no[replay.position])} 刀开始，"
                      f"每刀保持 {hold:g} 秒。", flush=True)
            await _set_state(state_node, "running")
            print(f"[mock] 回放中：共 {replay.remaining} 刀，每刀保持 {hold:g} 秒，"
                  "放完保持最后一帧。", flush=True)

            reset_requested = False
            while True:
                item = replay.next()
                if item is None:
                    await _set_state(state_node, "finished")
                    print("[mock] 回放完毕：保持最后一帧，不再出新刀；"
                          "收到重新演示指令后回到等待（Ctrl+C 停止）", flush=True)
                    while not await _take_reset(reset_node, reset_seen):
                        await asyncio.sleep(0.2)
                    await set_waiting()
                    reset_requested = True
                    break
                left, info = item
                stamp = datetime.now(timezone.utc)
                stamp_text = datetime.now().strftime("%H:%M:%S.%f")[:-3]
                await _write_frame(variables, indices, points, left, stamp)
                await cut_index_node.write_value(ua.DataValue(
                    ua.Variant(int(info["cut_no"]), ua.VariantType.Int32), SourceTimestamp=stamp))
                print(f"[mock] 原表第 {info['cut_no']} 刀 | {stamp_text} | "
                      f"原表推进 {info['distance_m']:.3f} m | 原表进刀时间 {info['cut_time']}",
                      flush=True)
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


def _mock_source(url: str, n_supports: int) -> SourceCfg:
    return SourceCfg(
        type="opcua", url=url,
        namespace_index=2, index_start=1, index_end=int(n_supports), index_step=1,
        points=["左前立柱压力", "右前立柱压力"],
        point_ids={"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"},
        refresh_seconds=MOCK_INTERVAL, tag="mock",
    )


def demo_config(port: int) -> Config:
    """固定 40109 演示配置；不依赖本项目运行态。"""
    cfg = Config()
    cfg.face = FaceCfg(
        id="40109", name="40109", n_supports=172, step_m=0.865,
        support_spacing_m=1.75, face_length_m=301.0,
    )
    cfg.source = _mock_source(f"opc.tcp://127.0.0.1:{port}", cfg.face.n_supports)
    return cfg


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="OPC UA mock：按真实历史数据逐刀回放（不含刀号）；默认等待项目侧的开始指令")
    ap.add_argument("--port", type=int, default=None, help=f"监听端口；默认 {DEMO_PORT}")
    ap.add_argument("--host", default="127.0.0.1",
                    help="监听/宣告地址；需要其他机器连接时用 0.0.0.0")
    ap.add_argument("--data", default=None, help=f"回放数据 xlsx（宽表）；默认 {DATA_XLSX}")
    ap.add_argument("--start-cut", type=int, default=None,
                    help="跳过等待，直接从原表第几刀开始回放；不给则等待项目侧的开始指令")
    ap.add_argument("--hold-seconds", type=float, default=None,
                    help=f"每刀保持的秒数；默认 {HOLD_SECONDS:g}；"
                         "等待开始指令时以指令里的出刀间隔为准")
    ap.add_argument("--print-all", action="store_true", help="打印全部支架点位（默认只打前 6 行）")
    args = ap.parse_args(argv)

    try:
        port = int(args.port or DEMO_PORT)
        hold = float(args.hold_seconds if args.hold_seconds is not None else HOLD_SECONDS)
        cfg = demo_config(port)
        asyncio.run(serve(cfg, port, args.host, data=args.data,
                          start_cut=args.start_cut, hold_seconds=hold,
                          print_all=bool(args.print_all)))
    except KeyboardInterrupt:
        print("[mock] 已停止", flush=True)
    except Exception as exc:  # 缺文件/数据不匹配等启动期错误
        print(f"[mock] 启动失败：{exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
