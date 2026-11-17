"""OPC UA 面后台任务：检修暂停 → 采集 → 切刀识别 → Service.ingest_cut → WebSocket。"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

import pandas as pd

from yyzj.config import Config
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.ingest.opcua.clock import OpcClock
from yyzj.ingest.recognizer import CutService
from yyzj.maintenance import in_maintenance

log = logging.getLogger("yyzj.opcua")

MAINTENANCE_CHECK_SECONDS = 30.0


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_stamp(value):
    """把库里的时间字符串还原为 datetime；失败返回 None。"""
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _tz_suspect(clock) -> bool:
    """时钟偏移疑似时区错标时返回 True（老/测试时钟没有该方法时视为正常）。"""
    fn = getattr(clock, "offset_suspect", None)
    return bool(fn()) if callable(fn) else False


def make_recognizer(cfg: Config, maintenance_enabled: bool = True,
                    numbering: dict | None = None) -> CutService:
    r = cfg.recognizer
    if r is None:
        raise RuntimeError(f"工作面 {cfg.face.id} 缺少 [recognizer] 配置")
    model = cfg.path(r.model)
    state = cfg.path(r.state)
    if not model.is_file():
        raise FileNotFoundError(f"切刀识别模型不存在：{model}")
    svc = CutService(
        model_file=model, state_file=state,
        supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
        start_cut=int(r.start_cut), base_distance=float(r.base_distance_m),
        decision_minutes=int(r.decision_minutes),
        maintenance_start_hour=int(r.maintenance_start_hour),
        maintenance_end_hour=int(r.maintenance_end_hour),
        maintenance_enabled=maintenance_enabled,
        pressure_min=float(r.pressure_min), pressure_max=float(r.pressure_max),
        fill_value=float(r.fill_value), threshold=r.threshold,
        min_gap_bins=r.min_gap_bins, valid_ratio_min=r.valid_ratio_min,
    )
    # 操作员锚点存在库里，优先于旧 state/config；这样停机期间改的锚点重启也生效。
    # 只允许“向前”，避免库里的旧值把已经落盘的事件编号拉回去造成撞号。
    if numbering:
        next_cut = numbering.get("next_cut_no")
        next_dist = numbering.get("next_distance_m")
        current = svc.numbering_snapshot()
        if (next_cut is not None and next_dist is not None
                and int(next_cut) >= int(current["next_cut_no"])):
            svc.set_anchor(int(next_cut), float(next_dist))
    return svc


def _parse_until(value) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.astimezone()
    except (TypeError, ValueError):
        return None


def _should_pause(rt, cfg: Config, clock: OpcClock) -> tuple[bool, datetime]:
    """根据 OPC 时间、检修窗口和手动覆盖判断是否应暂停。"""
    now_local, _ = clock.now()
    rec = cfg.recognizer
    if rec is None:
        return False, now_local
    start, end = int(rec.maintenance_start_hour), int(rec.maintenance_end_hour)
    with rt.opc_lock:
        mode = str(rt.maintenance.get("mode") or "auto")
        if mode == "resume":
            until = _parse_until(rt.maintenance.get("until"))
            if until is None or now_local >= until:
                rt.maintenance["mode"] = "auto"
                rt.maintenance["until"] = None
                mode = "auto"
            else:
                return False, now_local
    if start == end:
        return False, now_local
    return in_maintenance(now_local, start, end), now_local


async def _wake_or_sleep(rt, seconds: float) -> bool:
    """等待指定秒数，可被检修恢复或手动重连事件提前唤醒。

    返回 True 表示本次唤醒来自“重连 OPC”。
    """
    maintenance = getattr(rt, "maintenance_event", None)
    reconnect = getattr(rt, "reconnect_event", None)
    events = [event for event in (maintenance, reconnect) if event is not None]
    if not events:
        await asyncio.sleep(seconds)
        return False
    waiters = [asyncio.create_task(event.wait()) for event in events]
    try:
        await asyncio.wait(waiters, timeout=max(0.1, float(seconds)),
                           return_when=asyncio.FIRST_COMPLETED)
    finally:
        reconnect_requested = bool(reconnect is not None and reconnect.is_set())
        for task in waiters:
            task.cancel()
        for task in waiters:
            try:
                await task
            except asyncio.CancelledError:
                pass
        for event in events:
            event.clear()
    return reconnect_requested


async def _ingest_cycle(rt, cfg: Config, run, recognizer, publish, frame) -> int:
    """采集一轮 + 消费新增候选刀；整段持有 ingest_lock。

    锚点/回溯重编号接口也拿同一把锁，保证不会出现“改号改到一半又来了新刀”。
    """
    lock = getattr(rt, "ingest_lock", None)

    async def body() -> int:
        await run(recognizer.ingest, frame, False)
        events = recognizer.take_new_events()
        for e in events:
            await _ingest_event(rt, cfg, recognizer, run, publish, e,
                                origin="opcua", swallow=False)
        return len(events)

    if lock is None:
        return await body()
    async with lock:
        return await body()


# 原始分钟证据保留 7 天；每 6 小时清一次即可，不必每分钟扫表。
MINUTES_KEEP_DAYS = 7
_PRUNE_EVERY_SECONDS = 6 * 3600
_last_prune: dict[str, float] = {}


async def _persist_minutes(rt, cfg: Config, rows: list[dict], run=None) -> None:
    """把一轮采集压成"每分钟一行"落盘，供事后核对漏检/误检。

    只做证据留存，不参与计刀；失败不影响采集主链路。
    """
    db = getattr(rt, "db", None)
    if db is None or not rows:
        return
    stamp = rows[0].get("采集时间")
    if not stamp:
        return
    n = int(cfg.face.n_supports)
    by_index = {}
    for row in rows:
        try:
            by_index[int(row.get("支架编号"))] = row
        except (TypeError, ValueError):
            continue
    left = [by_index.get(i, {}).get("左前立柱压力") for i in range(1, n + 1)]
    right = [by_index.get(i, {}).get("右前立柱压力") for i in range(1, n + 1)]
    try:
        if run is not None:
            await run(db.upsert_minute, rt.face_id, stamp, left, right)
        else:
            db.upsert_minute(rt.face_id, stamp, left, right)
    except Exception:
        log.exception("face=%s 原始分钟证据落盘失败（%s）", rt.face_id, stamp)
        return
    now = asyncio.get_running_loop().time()
    if now - _last_prune.get(rt.face_id, 0.0) < _PRUNE_EVERY_SECONDS:
        return
    _last_prune[rt.face_id] = now
    cutoff = (datetime.now() - timedelta(days=MINUTES_KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    try:
        if run is not None:
            await run(db.prune_minutes, rt.face_id, cutoff)
        else:
            db.prune_minutes(rt.face_id, cutoff)
    except Exception:
        log.exception("face=%s 清理过期分钟证据失败", rt.face_id)


def _cut_from_event(cfg: Config, event: dict) -> dict | None:
    """候选刀事件（中文键）→ Service.ingest_cut 的 cut（英文键）。

    支架数与配置不一致时返回 None；调用方负责标记为已交付，避免每次启动
    都重放同一条坏事件。
    """
    cut = {
        "cut_no": int(event["相对刀数"]),
        "distance_m": float(event["推进距离_m"]),
        "cut_time": event.get("进刀时间"),
        "source_time": event.get("源时间"),
        "time_source": event.get("时间来源") or event.get("time_source") or "opc",
        "values": list(event.get("left") or []),
    }
    expected = int(cfg.face.n_supports)
    if len(cut["values"]) != expected:
        log.warning("face=%s 第 %s 刀支架数 %d 与配置 %d 不一致，跳过",
                    cfg.face.id, cut["cut_no"], len(cut["values"]), expected)
        return None
    return cut


async def _ingest_event(rt, cfg: Config, recognizer, run, publish, event: dict,
                        origin: str, swallow: bool = True) -> int:
    cut = _cut_from_event(cfg, event)
    if cut is None:
        recognizer.mark_event_delivered(int(event.get("相对刀数", 0)))
        return 0
    snapshot = rt.opc_snapshot() if hasattr(rt, "opc_snapshot") else {}
    cut["time_source"] = (snapshot.get("time_source") if isinstance(snapshot, dict) else None) \
        or cut.get("time_source")
    try:
        msgs = await run(rt.svc.ingest_cut, cut, cfg.source.tag or "opcua")
    except Exception:
        if not swallow:
            raise
        log.exception("face=%s 第 %s 刀重放失败，保留为未交付待下次启动重试",
                      rt.face_id, cut["cut_no"])
        return 0
    publish(msgs, origin=origin, face_id=rt.face_id)
    # 写库/确认无需写库后才标记；崩溃在 mark 之前会由下次启动重放。
    recognizer.mark_event_delivered(cut["cut_no"])
    return len(msgs)


async def _replay_events(rt, cfg: Config, recognizer, run, publish) -> None:
    """启动补偿：state 已落盘但 DB 还没有的候选刀重新走 ingest_cut。"""
    if getattr(rt, "db", None) is None or not hasattr(recognizer, "replayable_events"):
        return
    try:
        existing = await run(rt.db.cut_nos, rt.face_id)
        # DB 里已存在的先标记为已交付；随后只重放真正缺口的刀。
        if hasattr(recognizer, "mark_existing_delivered"):
            recognizer.mark_existing_delivered(existing)
        events = recognizer.replayable_events(existing)
    except Exception:
        log.exception("face=%s 启动重放检查失败", rt.face_id)
        return
    if not events:
        return
    log.info("face=%s 启动重放 %d 条未入库候选刀（DB 已有 %d 刀）",
             rt.face_id, len(events), len(existing))
    for event in events:
        await _ingest_event(rt, cfg, recognizer, run, publish, event,
                            origin="opcua-replay", swallow=True)


async def _pause(rt, cfg: Config, reader: OpcUaReader, recognizer: CutService,
                 clock: OpcClock, run) -> None:
    """（已废弃）保留函数名供外部调用方兼容；检修期间现在继续采集，不再断开 OPC。"""
    await run(recognizer.pause_for_maintenance)
    rt.opc_update(maintenance_paused=True, paused_at=_now(), clock=clock.snapshot())
    log.info("face=%s 进入检修（继续采集、不新增候选刀）", rt.face_id)


async def opcua_face_loop(rt, registry, hub, publish, run):
    """每个 OPC UA 工作面一个任务；断线自动重连，不阻塞其他面。"""
    cfg = rt.cfg
    rt.opc_update(task_running=True, startup_ok=None, startup_error=None)
    try:
        # 检修期间继续采集：由识别内核按行时间门控，禁止新增候选刀（Q35=B）。
        db = getattr(rt, "db", None)
        numbering = await run(db.get_numbering, rt.face_id) if db is not None else None
        recognizer = await run(make_recognizer, cfg, True, numbering)
        rt.recognizer = recognizer
    except Exception as exc:
        rt.opc_update(connected=False, last_error=str(exc), last_error_at=_now(),
                      startup_ok=False, startup_error=str(exc), task_running=False)
        log.exception("OPC UA 面 %s 识别内核初始化失败", rt.face_id)
        event = getattr(rt, "startup_event", None)
        if event is not None:
            event.set()
        return
    try:
        clock = OpcClock(cfg.var_dir / "opc_clock.json", cfg.source.url)

        async def on_connection_lost(exc: Exception) -> None:
            # 连接断开时立即把大屏状态改成“未连接”，并唤醒采集循环尽快重连，
            # 避免顶栏继续显示已连接。
            rt.opc_update(connected=False,
                          last_error=f"OPC UA 连接已断开：{exc}",
                          last_error_at=_now(), clock=clock.snapshot())
            event = getattr(rt, "reconnect_event", None)
            if event is not None:
                event.set()

        reader = OpcUaReader(cfg.source, on_connection_lost=on_connection_lost,
                             time_provider=clock.now)
    except Exception as exc:
        rt.opc_update(connected=False, last_error=str(exc), last_error_at=_now(),
                      startup_ok=False, startup_error=str(exc), task_running=False)
        log.exception("OPC UA 面 %s 采集器初始化失败", rt.face_id)
        event = getattr(rt, "startup_event", None)
        if event is not None:
            event.set()
        return
    rt.opc_update(startup_ok=True, startup_error=None)
    event = getattr(rt, "startup_event", None)
    if event is not None:
        event.set()
    # 识别内核初始化后先补偿上次崩溃窗口，再开始新的 OPC 连接。
    try:
        await _replay_events(rt, cfg, recognizer, run, publish)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("face=%s 启动重放失败，继续正常采集", rt.face_id)
    interval = max(1.0, float(cfg.source.refresh_seconds))
    rt.opc_update(clock=clock.snapshot())
    gap_state = {"id": None, "at": None}

    async def open_gap(reason: str) -> None:
        db = getattr(rt, "db", None)
        if db is None or gap_state["id"] is not None:
            return
        try:
            # 崩溃/重启后库里可能残留未闭合的缺口：直接接管，避免每次重启新增一条
            existing = await run(db.open_gap, rt.face_id)
            if existing is not None:
                gap_state["id"] = int(existing["id"])
                gap_state["at"] = _parse_stamp(existing.get("started_at"))
                return
            paused, _ = _should_pause(rt, cfg, clock)
            gap_state["at"] = datetime.now()
            gap_state["id"] = await run(
                db.add_gap, rt.face_id, clock.now()[0].strftime("%Y-%m-%d %H:%M:%S"),
                in_maintenance=paused, cuts_before=await run(db.max_cut, rt.face_id),
                note=reason)
        except Exception:
            log.exception("face=%s 写缺口记录失败", rt.face_id)

    async def close_gap() -> None:
        db = getattr(rt, "db", None)
        if db is None or gap_state["id"] is None:
            return
        try:
            seconds = None
            if gap_state["at"] is not None:
                seconds = (datetime.now() - gap_state["at"]).total_seconds()
            await run(db.close_gap, gap_state["id"],
                      clock.now()[0].strftime("%Y-%m-%d %H:%M:%S"),
                      seconds=seconds, cuts_after=await run(db.max_cut, rt.face_id))
        except Exception:
            log.exception("face=%s 关闭缺口记录失败", rt.face_id)
        finally:
            gap_state.update({"id": None, "at": None})

    try:
        while True:
            try:
                await reader.connect()
                rt.opc_update(connected=True, last_error=None, last_error_at=None)
                await clock.sync(reader)
                rt.opc_update(clock=clock.snapshot())
                in_maintenance = False
                while True:
                    paused, _ = _should_pause(rt, cfg, clock)
                    if paused and not in_maintenance:
                        # 制度检修：继续采集（保持 bins 与时间轴连续），只禁止新增候选刀
                        await run(recognizer.pause_for_maintenance)
                        rt.opc_update(maintenance_paused=True, paused_at=_now(),
                                      clock=clock.snapshot())
                        log.info("face=%s 进入检修：继续采集、不新增候选刀（OPC 时间 %s）",
                                 rt.face_id, clock.now()[0].isoformat(timespec="seconds"))
                        in_maintenance = True
                    elif not paused and in_maintenance:
                        await run(recognizer.resume_after_maintenance)
                        rt.opc_update(maintenance_paused=False, paused_at=None,
                                      clock=clock.snapshot())
                        log.info("face=%s 离开检修，恢复计刀（OPC 时间 %s）",
                                 rt.face_id, clock.now()[0].isoformat(timespec="seconds"))
                        in_maintenance = False
                    rows = await reader.read_rows()
                    await clock.sync(reader)
                    rt.opc_update(clock=clock.snapshot(),
                                  time_source=getattr(reader, "last_time_source", "local"))
                    if _tz_suspect(clock):
                        # 时区错标会把检修窗整体平移，宁可暂停计刀也不写错时间
                        rt.opc_update(
                            last_error="OPC 服务器时间与本机相差整小时，疑似时区错标；"
                                       "已暂停计刀，请核对服务器时区/校时", last_error_at=_now())
                        await open_gap("tz_suspect")
                    elif rows:
                        rt.opc_update(last_read_at=_now(), last_error=None, last_error_at=None)
                        await _persist_minutes(rt, cfg, rows, run)
                        frame = pd.DataFrame(rows)
                        added = await _ingest_cycle(rt, cfg, run, recognizer, publish, frame)
                        log.debug("face=%s OPC 采集 %d 行，新增候选刀 %d 条",
                                  rt.face_id, len(rows), added)
                        await close_gap()
                    if await _wake_or_sleep(rt, interval):
                        # 手动“重连 OPC”：关闭当前连接，回到外层重新 connect。
                        rt.opc_update(connected=False)
                        await reader.close()
                        break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                rt.opc_update(connected=False, last_error=str(exc), last_error_at=_now(),
                              clock=clock.snapshot())
                await open_gap(str(exc)[:200])
                connection_error = isinstance(exc, (ConnectionError, TimeoutError, OSError))
                retry = 5.0 if connection_error else min(30.0, max(5.0, interval))
                if connection_error:
                    # OPC 服务未启动/网络拒绝是现场最常见的可恢复情况，只打一行；
                    # 完整堆栈留给 debug，避免日志每 60 秒刷几十行。
                    log.warning("face=%s OPC UA 连接失败，%.0f 秒后重连：%s",
                                rt.face_id, retry, exc)
                    log.debug("OPC UA 连接失败详情", exc_info=True)
                else:
                    log.exception("face=%s OPC UA 采集失败，%.0f 秒后重连",
                                  rt.face_id, retry)
                await reader.close()
                await _wake_or_sleep(rt, retry)
    finally:
        rt.recognizer = None
        rt.opc_update(connected=False, task_running=False, maintenance_paused=False,
                      clock=clock.snapshot())
        await reader.close()
