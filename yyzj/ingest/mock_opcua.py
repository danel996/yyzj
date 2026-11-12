"""OPC UA mock 服务器：本地演示/测试，替代旧的 SQL 仿真器。

python run.py sim --face alz_mock
python run.py sim --face 40109_mock --scenario replay
"""
from __future__ import annotations

import argparse
import asyncio
import math
from datetime import datetime, timedelta
from urllib.parse import urlparse

import numpy as np
from asyncua import Server, ua

from yyzj.config import Config, load_config
from yyzj.core import data as core_data


class MockGenerator:
    """与真实 OPC 数据形态一致的简化压力发生器。"""

    def __init__(self, n_supports: int, step_m: float, seed: int = 42,
                 start: dict | None = None):
        self.n = int(n_supports)
        self.step = float(step_m)
        self.rng = np.random.default_rng(seed)
        self.base = np.linspace(28.0, 34.0, self.n)
        self.g = 0.0
        self.e = np.zeros(self.n)
        self.cut_no = 0
        self.distance = 0.0
        self.time = datetime.now().replace(microsecond=0)
        if start:
            self.cut_no = int(start.get("cut_no") or 0)
            self.distance = float(start.get("distance_m") or 0.0)
            t = start.get("cut_time")
            if t:
                try:
                    self.time = datetime.strptime(str(t)[:19], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    pass

    def step_cut(self) -> dict:
        self.g = 0.85 * self.g + self.rng.normal(0, 1.2)
        pulse = 2.5 * math.sin(self.cut_no / 6.0)
        self.e = 0.6 * self.e + self.rng.normal(0, 1.0, self.n)
        values = np.clip(self.base + self.g + pulse + self.e, 8.0, 58.0)
        values = np.round(values, 1)
        if self.rng.random() < 0.02:
            values[self.rng.choice(self.n, size=max(1, self.n // 50), replace=False)] = -1.0
        self.cut_no += 1
        self.distance = round(self.distance + self.step, 3)
        self.time += timedelta(minutes=1)
        return {"cut_no": self.cut_no, "distance_m": self.distance,
                "cut_time": self.time.strftime("%Y-%m-%d %H:%M:%S"),
                "values": values.tolist()}


class HistoryReplay:
    """把工作面标准逐刀表按顺序写到 OPC UA 点位，用于回放验证。

    逐刀表只有每刀的压力快照，没有1分钟时序；回放时每个快照占用一个
    `time_step_seconds` 判断周期，用于验证“OPC → 识别 → 入库/推送”链路，
    不代表现场真实时间间隔。
    """

    def __init__(self, cfg: Config):
        tb = core_data.load_history(cfg)
        self.total = len(tb)
        if not self.total:
            raise ValueError(f"工作面 {cfg.face.id} 的历史表为空，无法回放")
        if tb.values.shape[1] != int(cfg.face.n_supports):
            raise ValueError(
                f"历史表支架列数 {tb.values.shape[1]} 与 n_supports={cfg.face.n_supports} 不一致，无法回放")
        self.cut_no = [int(x) for x in tb.cut_no]
        self.distance = [float(x) for x in tb.distance_m]
        self.times = list(tb.cut_time)
        self.values = tb.values
        self.index = 0

    def next(self) -> dict | None:
        if self.index >= self.total:
            return None
        i = self.index
        self.index += 1
        row = self.values[i]
        values = [None if not np.isfinite(v) else float(v) for v in row]
        return {"cut_no": self.cut_no[i], "distance_m": self.distance[i],
                "cut_time": self.times[i], "values": values}


def _start_point(cfg: Config) -> dict | None:
    try:
        tb = core_data.load_history(cfg)
        if len(tb):
            return {"cut_no": int(tb.cut_no[-1]), "distance_m": float(tb.distance_m[-1]),
                    "cut_time": tb.cut_time[-1]}
    except Exception:
        pass
    return None


def _port_from_url(url: str, default: int = 4840) -> int:
    try:
        p = urlparse(url)
        return int(p.port or default)
    except (ValueError, TypeError):
        return default


async def serve(cfg: Config, interval: float, count: int, port: int | None,
                scenario: str, seed: int) -> None:
    source = cfg.source
    n = int(cfg.face.n_supports)
    points = [str(p) for p in source.points]
    point_ids = {p: str((source.point_ids or {}).get(p, p)) for p in points}
    endpoint_port = port or _port_from_url(source.url)
    endpoint = f"opc.tcp://127.0.0.1:{endpoint_port}"

    server = Server()
    await server.init()
    server.set_endpoint(endpoint)
    server.set_server_name(f"yyzj-mock-{cfg.face.id}")

    ns = 0
    while ns < int(source.namespace_index):
        ns = await server.register_namespace(f"urn:yyzj:mock:{ns}")
    if ns != int(source.namespace_index):
        raise RuntimeError(f"无法创建 namespace={source.namespace_index}，当前为 {ns}")

    variables: dict[int, dict[str, object]] = {}
    for index in range(int(source.index_start), int(source.index_end) + 1):
        obj = await server.nodes.objects.add_object(
            ua.NodeId(f"shields/{index}", ns), str(index))
        variables[index] = {}
        for point in points:
            node_id = str(source.node_id_template).format(
                namespace=ns, index=index, index_num=index, point=point,
                point_id=point_ids[point])
            # 模板通常形如 ns=2;s=shields/1/sensor/left_pressure1；
            # asyncua 的 NodeId 需要 identifier 本体，不能再带 ns=..;s= 前缀。
            identifier = node_id.split(";s=", 1)[1] if ";s=" in node_id else node_id
            node = await obj.add_variable(ua.NodeId(identifier, ns), point_ids[point],
                                          ua.Variant("0", ua.VariantType.String))
            variables[index][point] = node

    replay = HistoryReplay(cfg) if scenario == "replay" else None
    gen = None if replay else MockGenerator(n, cfg.face.step_m, seed=seed,
                                             start=_start_point(cfg))

    await server.start()
    mode = f"replay={replay.total} rows" if replay else f"scenario={scenario}"
    print(f"[mock] face={cfg.face.id} endpoint={endpoint} ns={ns} "
          f"supports={source.index_start}..{source.index_end} interval={interval}s {mode}",
          flush=True)
    cycle = 0
    try:
        while not count or cycle < count:
            cycle += 1
            if replay is not None:
                cut = replay.next()
                if cut is None:
                    print(f"[mock] 历史回放完成：{replay.total} 刀", flush=True)
                    break
            else:
                cut = gen.step_cut()
            values = cut["values"]
            if scenario == "faulty" and cycle % 7 == 0:
                values[0] = -1.0
            for i, index in enumerate(range(int(source.index_start), int(source.index_end) + 1)):
                for point in points:
                    v = values[i] if i < len(values) else None
                    node = variables[index][point]
                    await node.write_value(ua.Variant("-1" if v is None else str(v),
                                                       ua.VariantType.String))
            print(f"[mock] 第 {cut['cut_no']} 刀 {cut['distance_m']:.3f} m {cut['cut_time']}", flush=True)
            await asyncio.sleep(max(0.5, interval))
    finally:
        await server.stop()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="OPC UA mock 服务器（替代旧 SQL 仿真器）")
    ap.add_argument("--face", default=None, help="工作面 id；默认 default_face")
    ap.add_argument("--faces-dir", default=None, help="工作面 profile 目录")
    ap.add_argument("--interval", type=float, default=None, help="每轮秒数；默认取 source.refresh_seconds")
    ap.add_argument("--count", type=int, default=0, help="生成 N 轮后退出；0=一直运行")
    ap.add_argument("--port", type=int, default=None, help="本地监听端口；默认从 source.url 提取")
    ap.add_argument("--scenario", choices=["normal", "faulty", "replay"], default="normal",
                    help="normal=合成压力；faulty=注入异常；replay=回放 history_xlsx 逐刀快照")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    cfg = load_config(faces_dir=args.faces_dir)
    face_id = cfg.app.default_face if args.face is None else args.face
    try:
        cfg = cfg.for_face(face_id)
    except KeyError:
        print(f"未知工作面：{face_id}")
        return 1
    if cfg.source.type != "opcua":
        print(f"工作面 {face_id} 的 source.type={cfg.source.type}，mock 只支持 opcua profile")
        return 1
    interval = cfg.source.refresh_seconds if args.interval is None else args.interval
    try:
        asyncio.run(serve(cfg, float(interval), int(args.count), args.port, args.scenario, args.seed))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
