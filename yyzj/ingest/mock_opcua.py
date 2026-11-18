"""OPC UA mock：按真实历史数据逐刀回放，供 40109 演示与联调。

设计约束（见 docs/仿真节奏与演示配置.md）：
- **只回放真实值**：不造数据、不加噪声、不做随机游走、不插入人造卸载脉冲；
- 数据来自 `datas/40109mock_401-422刀.xlsx`（原 40109 总表的第 401–422 刀，前 400 刀已作为
  历史数据导入）；每刀整体写入一次，保持一个出刀间隔后换下一刀；
  发完后**不退出**，保持最后一帧（大屏仍显示已连接，不会再出新刀）；
- 两种启动方式：
  - `--face <id|auto>`：从配置库读该演示面的“演示出刀间隔”作为每刀保持秒数，从面库读
    下一刀刀号作为起点，端口取面配置的 URL；`auto` 选端口匹配的唯一演示面；
  - 不带 `--face`：独立调试，`--hold-seconds` / `--start-cut` 手工指定，不读配置库；
- 压力点位不含刀号/推进距离：刀号与距离由项目侧识别器 + 锚点决定；
  另有只读节点 `demo/cut_index`（当前帧的原表刀号），只供项目侧核对 mock 进度，不参与编号；
- 点位值以 String 暴露（与现场一致），并写入 SourceTimestamp（UaExpert 可对照）；
- 原表只有“左前立柱压力”一路，右前立柱压力与左前相同（平台要求两个点位都存在）。

启动：
    opcua_mock_server.bat                    # = --face auto
    python -m yyzj.ingest.mock_opcua --hold-seconds 5 --start-cut 410
"""
from __future__ import annotations

import argparse
import asyncio
import math
from datetime import datetime, timezone
from urllib.parse import urlparse

from asyncua import Server, ua

from yyzj.config import Config, FaceCfg, SourceCfg
from yyzj.core import data as core_data
from yyzj.ingest import demo_pace

# 与现场 UaExpert 截图一致的地址空间根/分组。
ROOT_NAME = "Alz液压支架"
GROUP_NAME = "传感器"

DEMO_PORT = 4890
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
            first, last = int(table.cut_no[0]), int(table.cut_no[-1])
            matches = [i for i, no in enumerate(table.cut_no) if int(no) == int(start_cut)]
            if matches:
                self.position = matches[0]
            elif int(start_cut) > last:
                self.position = self.total - 1
                self.exhausted = True
            else:
                raise ValueError(
                    f"起始刀 {start_cut} 不在回放数据范围内（{first}–{last}）")

    @property
    def remaining(self) -> int:
        return self.total - self.position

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


async def serve(cfg: Config, port: int, host: str = "127.0.0.1", *,
                data: str | None = None, start_cut: int | None = None,
                hold_seconds: float = HOLD_SECONDS, print_all: bool = False,
                refresh_seconds: float | None = None) -> None:
    """refresh_seconds：按面启动时传入面的采集周期，用于“保持时间太短”提示；独立调试为 None。"""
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
                ua.Variant("0", ua.VariantType.String))
            await _set_display_name(node, _display_name(index, point))
            variables[index][point] = node
            table_rows.append({"node_id": node_id, "display_name": _display_name(index, point),
                               "point": point, "index": index})

    # 只读节点：当前帧在原表里的刀号；项目侧据此核对 mock 进度与面刀号是否一致
    demo_obj = await server.nodes.objects.add_object(
        ua.NodeId("demo", ns), ua.QualifiedName("demo", ns))
    cut_index_node = await demo_obj.add_variable(
        ua.NodeId(demo_pace.CUT_INDEX_NODE, ns), ua.QualifiedName("cut_index", ns),
        ua.Variant(0, ua.VariantType.Int32))

    hold = max(0.05, float(hold_seconds))
    replay = CutReplay(cfg, data=data, start_cut=start_cut)
    await server.start()
    print(f"[mock] face={cfg.face.id} endpoint={endpoint} ns={ns} "
          f"supports={start}..{end} points={len(node_points)} 数据={data or DATA_XLSX}",
          flush=True)
    if replay.exhausted:
        print("[mock] 工作面已越过回放数据末刀：只保持最后一帧，不会再出新刀。", flush=True)
    else:
        print(f"[mock] 只回放真实数据：共 {replay.remaining} 刀，每刀保持 {hold:g} 秒，"
              "放完保持最后一帧；右前立柱压力与左前相同（原表只有左前一路）。", flush=True)
    if refresh_seconds is not None and hold < 3 * float(refresh_seconds):
        print(f"[mock] 注意：每刀保持 {hold:g} 秒小于面的采集周期 {float(refresh_seconds):g}s 的 3 倍，"
              "项目侧需要连续两次读到同一帧才确认新刀，可能漏刀。", flush=True)
    print("[mock] 压力点位不含刀号/推进距离，编号以项目侧识别器与锚点为准；Ctrl+C 停止。",
          flush=True)

    try:
        while True:
            item = replay.next()
            if item is None:
                print("[mock] 数据已全部回放完毕：保持最后一帧，不再出新刀（Ctrl+C 停止）", flush=True)
                await asyncio.Event().wait()
            left, info = item
            # 右前与左前相同：不造值
            series = {points[0]: left}
            if len(points) > 1:
                series[points[1]] = left
            stamp = datetime.now(timezone.utc)
            stamp_text = datetime.now().strftime("%H:%M:%S.%f")[:-3]
            for i, index in enumerate(indices):
                for point in points:
                    arr = series.get(point, left)
                    value = arr[i] if i < len(arr) else None
                    node = variables[index].get(point)
                    if node is None:
                        continue
                    await node.write_value(ua.DataValue(
                        ua.Variant("-1" if value is None else str(value),
                                   ua.VariantType.String),
                        SourceTimestamp=stamp))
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
            await asyncio.sleep(hold)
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


def _url_port(url: str) -> int | None:
    try:
        return urlparse(str(url or "")).port
    except ValueError:
        return None


def resolve_face(config_db: str | None, face: str, port: int | None,
                 cfg: Config | None = None) -> dict:
    """按面启动：返回 {face_id, port, hold_seconds, start_cut, refresh_seconds}。

    face="auto" 时在配置库里找演示面（tag=mock 且设置了演示出刀间隔），
    指定 --port 时只看 URL 端口匹配的面；必须恰好一个。cfg 仅供测试注入。
    只读面库（下一刀刀号），不写任何数据。
    """
    from yyzj.config import load_config
    from yyzj.storage.db import Db

    if cfg is None:
        cfg = load_config(config_db=config_db)
    demo_faces = {fid: p for fid, p in cfg.faces.items() if demo_pace.is_demo(p.source)}
    if face == "auto":
        candidates = [fid for fid, p in demo_faces.items()
                      if port is None or _url_port(p.source.url) == int(port)]
        if not candidates:
            raise ValueError("配置库里没有演示面（mock 数据源且设置了演示出刀间隔）"
                             + (f"，或端口不是 {port}" if port is not None else "")
                             + "；请先新建 40109 演示面，或用 --face <id> 指定")
        if len(candidates) > 1:
            raise ValueError(f"有多个演示面：{', '.join(sorted(candidates))}；请用 --face <id> 指定")
        face = candidates[0]
    profile = cfg.faces.get(face)
    if profile is None:
        raise ValueError(f"工作面不存在：{face}")
    if face not in demo_faces:
        raise ValueError(f"工作面 {face} 不是演示面（需要 mock 数据源并设置演示出刀间隔）")
    source = profile.source
    face_port = _url_port(source.url)
    if port is not None and face_port is not None and int(port) != face_port:
        raise ValueError(f"--port {port} 与工作面 {face} 的 OPC 地址端口 {face_port} 不一致")
    db = Db(cfg.for_face(face).db_path)
    numbering = db.get_numbering(face) or {}
    start_cut = max(int(db.max_cut(face)) + 1, int(numbering.get("next_cut_no") or 0))
    return {"face_id": face, "port": int(port or face_port or DEMO_PORT),
            "hold_seconds": demo_pace.demo_cut_seconds(source),
            "start_cut": start_cut,
            "refresh_seconds": demo_pace.refresh_for(demo_pace.demo_cut_seconds(source))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="OPC UA mock：按真实历史数据逐刀回放（不含刀号）")
    ap.add_argument("--face", default=None,
                    help="按演示面启动：工作面 id 或 auto；出刀间隔与起始刀号取自该面配置")
    ap.add_argument("--config-db", default=None, help="配置库路径；默认 config/yyzj.db（仅 --face 用）")
    ap.add_argument("--port", type=int, default=None, help=f"监听端口；默认 {DEMO_PORT}（--face 时取面配置）")
    ap.add_argument("--host", default="127.0.0.1",
                    help="监听/宣告地址；需要其他机器连接时用 0.0.0.0")
    ap.add_argument("--data", default=None, help=f"回放数据 xlsx（宽表）；默认 {DATA_XLSX}")
    ap.add_argument("--start-cut", type=int, default=None,
                    help="从原表的第几刀开始回放；--face 时默认取面的下一刀，否则从头")
    ap.add_argument("--hold-seconds", type=float, default=None,
                    help=f"每刀保持的秒数（仅独立调试）；默认 {HOLD_SECONDS:g}；--face 时取演示出刀间隔")
    ap.add_argument("--print-all", action="store_true", help="打印全部支架点位（默认只打前 6 行）")
    args = ap.parse_args(argv)

    try:
        refresh = None
        if args.face:
            if args.hold_seconds is not None:
                raise ValueError("--face 模式下出刀间隔取自工作面配置，不能再指定 --hold-seconds；"
                                 "要改请在“配置 OPC”里修改演示出刀间隔")
            info = resolve_face(args.config_db, args.face, args.port)
            port = info["port"]
            hold = float(info["hold_seconds"])
            refresh = float(info["refresh_seconds"])
            start_cut = args.start_cut if args.start_cut is not None else info["start_cut"]
            print(f"[mock] 演示面 {info['face_id']}：每 {hold:g} 秒一刀，"
                  f"从原表第 {start_cut} 刀开始", flush=True)
        else:
            port = int(args.port or DEMO_PORT)
            hold = float(args.hold_seconds if args.hold_seconds is not None else HOLD_SECONDS)
            start_cut = args.start_cut
        cfg = demo_config(port)
        asyncio.run(serve(cfg, port, args.host, data=args.data,
                          start_cut=start_cut, hold_seconds=hold,
                          print_all=bool(args.print_all), refresh_seconds=refresh))
    except KeyboardInterrupt:
        print("[mock] 已停止", flush=True)
    except Exception as exc:  # 缺文件/数据不匹配等启动期错误
        print(f"[mock] 启动失败：{exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
