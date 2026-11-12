"""OPC UA 面后台任务：采集 → 切刀识别 → Service.ingest_cut → WebSocket。"""
from __future__ import annotations

import asyncio
import logging

import pandas as pd

from yyzj.config import Config
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.ingest.recognizer import CutService

log = logging.getLogger("yyzj.opcua")


def make_recognizer(cfg: Config) -> CutService:
    r = cfg.recognizer
    if r is None:
        raise RuntimeError(f"工作面 {cfg.face.id} 缺少 [recognizer] 配置")
    model = cfg.path(r.model)
    state = cfg.path(r.state)
    if not model.is_file():
        raise FileNotFoundError(f"切刀识别模型不存在：{model}")
    return CutService(
        model_file=model, state_file=state,
        supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
        start_cut=int(r.start_cut), base_distance=float(r.base_distance_m),
        decision_minutes=int(r.decision_minutes),
        maintenance_start_hour=int(r.maintenance_start_hour),
        maintenance_end_hour=int(r.maintenance_end_hour),
        pressure_min=float(r.pressure_min), pressure_max=float(r.pressure_max),
        fill_value=float(r.fill_value), threshold=r.threshold,
        min_gap_bins=r.min_gap_bins, valid_ratio_min=r.valid_ratio_min,
    )


async def opcua_face_loop(rt, registry, hub, publish, run):
    """每个 OPC UA 工作面一个任务；断线自动重连，不阻塞其他面。"""
    cfg = rt.cfg
    try:
        recognizer = await run(make_recognizer, cfg)
    except Exception:
        log.exception("OPC UA 面 %s 识别内核初始化失败", rt.face_id)
        return
    reader = OpcUaReader(cfg.source)
    interval = max(1.0, float(cfg.source.refresh_seconds))
    try:
        while True:
            try:
                await reader.connect()
                while True:
                    rows = await reader.read_rows()
                    if rows:
                        frame = pd.DataFrame(rows)
                        await run(recognizer.ingest, frame, False)
                        events = recognizer.take_new_events()
                        for e in events:
                            cut = {
                                "cut_no": int(e["相对刀数"]),
                                "distance_m": float(e["推进距离_m"]),
                                "cut_time": e.get("进刀时间"),
                                "values": list(e.get("left") or []),
                            }
                            if len(cut["values"]) != int(cfg.face.n_supports):
                                log.warning("face=%s 第 %s 刀支架数 %d 与配置 %d 不一致，跳过",
                                            rt.face_id, cut["cut_no"], len(cut["values"]),
                                            int(cfg.face.n_supports))
                                continue
                            msgs = await run(rt.svc.ingest_cut, cut, cfg.source.tag or "opcua")
                            publish(msgs, origin="opcua", face_id=rt.face_id)
                        log.debug("face=%s OPC 采集 %d 行，新增候选刀 %d 条",
                                  rt.face_id, len(rows), len(events))
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("face=%s OPC UA 采集失败，%s 秒后重连", rt.face_id, max(5.0, interval))
                await reader.close()
                await asyncio.sleep(min(30.0, max(5.0, interval)))
    finally:
        await reader.close()
