"""独立 OPC UA mock：40180 标定验收面，按真实历史数据分阶段回放（默认 40180 端口）。

40180 是独立验收面，数据取自现场 40108 总表；与 40086 / 40109 互不影响。
默认等待 serve 的开始指令；使用 ``--start-cut 801`` 可在 serve 未启动时直接回放。

阶段：
- 801–900：正常回放，每刀保持 5 秒；
- paused：所有压力写 -1，等待 ``demo/resume`` 或控制台回车；
- 901–950：正常回放；
- 951–1000：每 5 秒写同一组 2.5 MPa，持续 50 个出刀间隔，``demo/cut_index`` 保持 950；
- finished：保持最后一帧，不循环、不退出。数据文件保留 1001–1025 刀，本场景不使用。

设计约束：
- 只回放真实值；停机段是唯一的合成数据（固定 2.5 MPa），用于模拟支架停机；
- 不读配置库，不由 serve 启停；
- 右前立柱压力复用左前值；
- SourceTimestamp 写当前墙钟，业务时间由 serve 的 ``demo_pace`` 统一推算。

启动：
    opcua_mock_server_40180.bat --start-cut 801
"""
from __future__ import annotations

import argparse
import asyncio
import math
import sys
import threading
import time
from datetime import datetime, timezone

from asyncua import Server, ua

from yyzj.config import Config, FaceCfg, SourceCfg
from yyzj.core import data as core_data

ROOT_NAME = "Alz液压支架"
GROUP_NAME = "传感器"

FACE_ID = "40180"
FACE_NAME = "40180"
N_SUPPORTS = 221
STEP_M = 1.0
SUPPORT_SPACING_M = 1.75
FACE_LENGTH_M = 386.75
NAMESPACE_INDEX = 2
NODE_ID_TEMPLATE = "ns={namespace};s=shields/{index}/sensor/{point_id}"
POINTS = ("左前立柱压力", "右前立柱压力")
POINT_IDS = {"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"}

DEMO_HOST = "127.0.0.1"
DEMO_PORT = 40180
DATA_XLSX = "datas/40180mock_801-1025刀.xlsx"
HOLD_SECONDS = 5.0
DEMO_CUT_SECONDS = 5.0
DEMO_INTERVAL_SECONDS = 3600.0

CUT_INDEX_NODE = "demo/cut_index"
STATE_NODE = "demo/state"
START_CUT_NODE = "demo/start_cut"
HOLD_SECONDS_NODE = "demo/hold_seconds"
RESET_NODE = "demo/reset"
RESUME_NODE = "demo/resume"


class ReplayPlan:
    """阶段边界与停机帧；不依赖 OPC，便于单元测试。"""

    def __init__(self, *, n_supports: int = N_SUPPORTS, first_cut: int = 801,
                 last_cut: int = 1025, pause_cut: int = 900, fault_start: int = 951,
                 fault_end: int = 1000, fault_mpa: float = 2.5):
        if int(n_supports) <= 0:
            raise ValueError("n_supports 必须大于 0")
        if not 0 < fault_mpa < 5:
            raise ValueError("停机压力必须在 0–5 MPa 之间")
        self.n_supports = int(n_supports)
        self.first_cut = int(first_cut)
        self.last_cut = int(last_cut)
        self.pause_cut = int(pause_cut)
        self.resume_cut = int(pause_cut) + 1
        self.fault_start = int(fault_start)
        self.fault_end = int(fault_end)
        self.fault_mpa = float(fault_mpa)

    def phase(self, cut_no: int) -> str:
        if cut_no <= self.pause_cut:
            return "normal"
        if cut_no < self.fault_start:
            return "normal"
        if cut_no <= self.fault_end:
            return "fault"
        return "after"

    def pause_after(self, cut_no: int) -> bool:
        return int(cut_no) == self.pause_cut

    def progress(self, cut_no: int) -> int:
        """serve 核对用的进度刀号：停机段冻结在停机前最后一刀。"""
        if cut_no >= self.fault_start:
            return self.fault_start - 1
        return int(cut_no)

    def fault_frame(self) -> list[float]:
        return [self.fault_mpa] * self.n_supports

    @property
    def fault_cut_count(self) -> int:
        return self.fault_end - self.fault_start + 1

    @property
    def data_cut_count(self) -> int:
        """数据文件总刀数；本场景只回放到 1000。"""
        return self.last_cut - self.first_cut + 1


class CutReplay:
    """按刀读取真实历史；停机帧由 ReplayPlan 覆盖。"""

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
        first, last = int(self.table.cut_no[0]), int(self.table.cut_no[-1])
        matches = [i for i, no in enumerate(self.table.cut_no) if int(no) == int(start_cut)]
        if not matches:
            raise ValueError(f"起始刀 {start_cut} 不在回放数据范围内（{first}-{last}）")
        self.position = matches[0]

    @property
    def remaining(self) -> int:
        return self.total - self.position

    def rewind(self) -> None:
        self.position = 0

    def next(self) -> tuple[list, dict] | None:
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


async def _take_counter(node, seen: dict) -> bool:
    """递增计数器节点：值变化一次算一次请求。"""
    value = int(await node.read_value() or 0)
    if value == seen["value"]:
        return False
    seen["value"] = value
    return True


def _start_stdin_resume(event: threading.Event) -> None:
    """控制台回车恢复；非交互环境不启动线程。"""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return
    except Exception:
        return

    def worker():
        while True:
            try:
                input()
            except (EOFError, OSError):
                return
            event.set()

    threading.Thread(target=worker, name="mock40180-resume", daemon=True).start()


def demo_config(port: int = DEMO_PORT, host: str = DEMO_HOST) -> Config:
    """固定 40180 演示配置；不读取配置库，也不依赖项目运行态。"""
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
        refresh_seconds=round(DEMO_CUT_SECONDS / 6, 3), tag="mock",
        demo_cut_seconds=DEMO_CUT_SECONDS,
        demo_interval_seconds=DEMO_INTERVAL_SECONDS,
    )
    return cfg


async def serve(cfg: Config, port: int, host: str = DEMO_HOST, *,
                data: str | None = None, start_cut: int | None = None,
                hold_seconds: float = HOLD_SECONDS, print_all: bool = False) -> None:
    source = cfg.source
    start = int(source.index_start)
    end = int(source.index_end)
    step = max(1, int(source.index_step or 1))
    indices = list(range(start, end + 1, step))
    if not indices:
        raise ValueError("支架范围为空，无法启动 mock")
    if len(indices) != N_SUPPORTS:
        raise ValueError(f"支架范围实际 {len(indices)} 个，与 40180 面的 {N_SUPPORTS} 架不一致")

    replay = CutReplay(cfg, data=data, start_cut=start_cut)
    plan = ReplayPlan(n_supports=len(indices))
    hold = max(0.05, float(hold_seconds))

    points = [str(p) for p in source.points]
    endpoint = f"opc.tcp://{host}:{port}"

    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_server_name(f"yyzj-mock-{FACE_ID}")

    ns = 0
    while ns < int(source.namespace_index):
        ns = await server.register_namespace(f"urn:yyzj:mock40180:{ns}")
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
            identifier = node_id.split(";s=", 1)[1] if ";s=" in node_id else node_id
            node = await group.add_variable(
                ua.NodeId(identifier, ns), ua.QualifiedName(point, ns),
                ua.Variant("-1", ua.VariantType.String))
            await _set_display_name(node, _display_name(index, point))
            variables[index][point] = node
            table_rows.append({"node_id": node_id, "display_name": _display_name(index, point),
                               "point": point, "index": index})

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
    resume_node = await demo_obj.add_variable(
        ua.NodeId(RESUME_NODE, ns), ua.QualifiedName("resume", ns),
        ua.Variant(0, ua.VariantType.Int32))
    for node in (start_node, hold_node, reset_node, resume_node):
        await node.set_writable()

    await server.start()
    print(f"[mock40180] endpoint={endpoint} ns={ns} supports={start}..{end} "
          f"points={len(points)} 数据={data or DATA_XLSX}", flush=True)
    print("[mock40180] 独立运行：不读配置库；801-900 后暂停写 -1，resume 后 901-1000；"
          "951-1000 为 2.5 MPa 停机段；Ctrl+C 停止。", flush=True)

    async def write_values(values) -> None:
        await _write_frame(variables, indices, points, values, datetime.now(timezone.utc))

    async def set_waiting() -> None:
        replay.rewind()
        await write_values([None] * len(indices))
        await cut_index_node.write_value(ua.DataValue(
            ua.Variant(0, ua.VariantType.Int32)))
        await _set_state(state_node, "waiting")
        await start_node.write_value(ua.DataValue(ua.Variant(0, ua.VariantType.Int32)))
        await hold_node.write_value(ua.DataValue(ua.Variant(0.0, ua.VariantType.Double)))

    async def set_cut_index(cut_no: int) -> None:
        await cut_index_node.write_value(ua.DataValue(
            ua.Variant(int(cut_no), ua.VariantType.Int32),
            SourceTimestamp=datetime.now(timezone.utc)))

    async def sleep_with_reset(seconds: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(seconds))
        while True:
            if await _take_counter(reset_node, reset_seen):
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(0.2, remaining))

    async def pause_and_wait() -> str:
        """写 -1 并等待恢复；返回 resume / reset。"""
        await _set_state(state_node, "paused")
        await set_cut_index(plan.pause_cut)
        print(f"[mock40180] 已到第 {plan.pause_cut} 刀：压力写 -1，等待 ``demo/resume`` "
              "或控制台回车；serve 的开始指令不会跳过此边界。", flush=True)
        while True:
            await write_values([None] * len(indices))
            if await _take_counter(reset_node, reset_seen):
                return "reset"
            if await _take_counter(resume_node, resume_seen):
                resume_event.clear()
                return "resume"
            if resume_event.is_set():
                resume_event.clear()
                return "resume"
            await asyncio.sleep(0.5)

    async def wait_for_start() -> float:
        first, last = plan.first_cut, plan.last_cut
        reported = None
        while True:
            if await _take_counter(reset_node, reset_seen):
                reported = None
                await set_waiting()
                continue
            wanted = int(await start_node.read_value() or 0)
            if wanted > 0:
                if first <= wanted <= last:
                    replay.seek(wanted)
                    hold_value = float(await hold_node.read_value() or 0.0)
                    return max(0.05, hold_value if hold_value > 0 else hold)
                if reported != wanted:
                    reported = wanted
                    await _set_state(state_node, "out_of_range")
                    print(f"[mock40180] 收到开始指令：起始刀 {wanted} 不在回放范围 "
                          f"{first}–{last}，继续等待", flush=True)
            await asyncio.sleep(0.2)

    reset_seen = {"value": int(await reset_node.read_value() or 0)}
    resume_seen = {"value": int(await resume_node.read_value() or 0)}
    resume_event = threading.Event()
    _start_stdin_resume(resume_event)

    try:
        while True:
            if start_cut is not None:
                replay.seek(start_cut)
                start_cut = None
            else:
                await set_waiting()
                print("[mock40180] 等待 serve 的开始指令；所有点位暂为 -1。", flush=True)
                hold = await wait_for_start()

            await _set_state(state_node, "running")
            print(f"[mock40180] 回放中：从第 {int(replay.table.cut_no[replay.position])} 刀，"
                  f"每刀保持 {hold:g} 秒。", flush=True)

            reset_requested = False
            cuts = [int(x) for x in replay.table.cut_no[replay.position:]]
            for cut_no in cuts:
                if cut_no > plan.fault_end:
                    break
                item = replay.next()
                if item is None:
                    break
                left, info = item
                if plan.phase(cut_no) == "fault":
                    left = plan.fault_frame()
                stamp = datetime.now(timezone.utc)
                stamp_text = stamp.astimezone().strftime("%Y-%m-%d %H:%M:%S")
                # 先写进度刀号再写压力：serve 在读取前后各读一次 cut_index，
                # 这样它不会把新压力帧配上旧刀号而触发不可恢复的错位丢弃。
                await set_cut_index(plan.progress(cut_no))
                await _write_frame(variables, indices, points, left, stamp)
                label = "停机" if plan.phase(cut_no) == "fault" else "正常"
                print(f"[mock40180] 第 {cut_no} 刀（{label}） | {stamp_text} | "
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
                if await sleep_with_reset(hold):
                    await set_waiting()
                    reset_requested = True
                    break
                if plan.pause_after(cut_no):
                    action = await pause_and_wait()
                    if action == "reset":
                        await set_waiting()
                        reset_requested = True
                        break
                    await _set_state(state_node, "running")
            if reset_requested:
                continue

            await _set_state(state_node, "finished")
            print("[mock40180] 回放完毕（含 50 个停机间隔）：保持最后一帧，不循环；"
                  "收到 reset 后回到等待（Ctrl+C 停止）", flush=True)
            while not await _take_counter(reset_node, reset_seen):
                await asyncio.sleep(0.2)
            await set_waiting()
    finally:
        await server.stop()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="独立 OPC UA mock：40180 验收面，分阶段回放 40108 数据；默认等待 serve 开始指令")
    ap.add_argument("--port", type=int, default=None, help=f"监听端口；默认 {DEMO_PORT}")
    ap.add_argument("--host", default=DEMO_HOST,
                    help="监听/宣告地址；需要其他机器连接时用 0.0.0.0")
    ap.add_argument("--data", default=None, help=f"回放数据 xlsx（宽表）；默认 {DATA_XLSX}")
    ap.add_argument("--start-cut", type=int, default=None,
                    help="跳过等待，直接从指定刀回放（本场景用 801）")
    ap.add_argument("--hold-seconds", type=float, default=None,
                    help=f"每刀保持秒数；默认 {HOLD_SECONDS:g}；等待模式下以 serve 的 hold_seconds 为准")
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
        print("[mock40180] 已停止", flush=True)
    except Exception as exc:
        print(f"[mock40180] 启动失败：{exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
