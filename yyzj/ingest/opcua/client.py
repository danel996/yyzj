"""OPC UA 采集客户端（从 alz-opc-ua 提取，只保留主项目需要的批量读取）。"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from asyncua import Client

from yyzj.config import SourceCfg

log = logging.getLogger("yyzj.opcua")


@dataclass
class Target:
    index: int
    point: str
    node_id: str
    value: object = None
    error: str = ""


def build_targets(source: SourceCfg) -> list[Target]:
    """按支架范围/点位模板构造 OPC UA 目标。"""
    if str(source.node_id_mode).lower() != "string":
        raise ValueError("当前主项目 OPC 采集只支持 node_id_mode='string'")
    targets: list[Target] = []
    points = [str(p) for p in source.points]
    for index in range(int(source.index_start), int(source.index_end) + 1, int(source.index_step)):
        for point in points:
            point_id = str((source.point_ids or {}).get(point, point))
            node_id = str(source.node_id_template).format(
                namespace=int(source.namespace_index), index=index, index_num=index,
                point=point, point_id=point_id)
            targets.append(Target(index=index, point=point, node_id=node_id))
    return targets


class OpcUaReader:
    """一次连接、多轮批量读取；断线由外层循环负责重连。"""

    def __init__(self, source: SourceCfg):
        self.source = source
        self.client: Client | None = None
        self.targets = build_targets(source)
        self.cycle = 0
        self._batch = 200
        self._clock: datetime | None = None

    async def connect(self):
        self.client = Client(url=self.source.url, timeout=float(self.source.timeout_seconds))
        await self.client.connect()
        log.info("OPC UA 已连接：%s，点位 %d 个", self.source.url, len(self.targets))

    async def close(self):
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None

    async def read_rows(self) -> list[dict]:
        """读取一轮，返回 Excel 识别内核要求的行（每支架一行）。"""
        if self.client is None:
            raise RuntimeError("OPC UA 未连接")
        for target in self.targets:
            target.value = None
            target.error = ""
        for offset in range(0, len(self.targets), self._batch):
            chunk = self.targets[offset:offset + self._batch]
            nodes = [self.client.get_node(t.node_id) for t in chunk]
            try:
                values = await self.client.read_attributes(nodes)
            except Exception as exc:
                for target in chunk:
                    target.error = f"读取失败：{exc}"
                continue
            for target, data_value in zip(chunk, values):
                status = data_value.StatusCode
                if status is not None and status.is_bad():
                    target.error = status.name
                    continue
                target.value = data_value.Value.Value if data_value.Value is not None else None

        step = float(getattr(self.source, "time_step_seconds", 0.0) or 0.0)
        if step > 0:
            if self._clock is None:
                # mock 时钟从下一个 5 分钟整点开始，确保每轮都落在判断周期上
                base = datetime.now().replace(second=0, microsecond=0)
                rem = base.minute % 5
                if rem:
                    base += timedelta(minutes=5 - rem)
                self._clock = base
            else:
                self._clock += timedelta(seconds=step)
            stamp = self._clock.strftime("%Y-%m-%d %H:%M:%S")
        else:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.cycle += 1
        points = [str(p) for p in self.source.points]
        by_index: dict[int, dict[str, Target]] = {}
        for target in self.targets:
            by_index.setdefault(target.index, {})[target.point] = target
        rows = []
        for index in sorted(by_index):
            values = []
            errors = []
            for point in points:
                target = by_index[index].get(point)
                if target is None or target.error:
                    values.append(None)
                    if target is not None and target.error:
                        errors.append(f"{point}:{target.error}")
                else:
                    values.append(target.value)
            rows.append({"采集时间": stamp, "轮次": self.cycle, "支架编号": index,
                         "左前立柱压力": values[0] if len(values) > 0 else None,
                         "右前立柱压力": values[1] if len(values) > 1 else None,
                         "异常": "; ".join(errors)})
        return rows
