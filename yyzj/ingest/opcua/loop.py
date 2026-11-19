"""OPC UA 面后台任务：检修暂停 → 采集 → 切刀识别 → Service.ingest_cut → WebSocket。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from datetime import datetime, timedelta

import pandas as pd

from yyzj.config import Config
from yyzj.ingest import demo_pace
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.ingest.opcua.clock import OpcClock
from yyzj.ingest.recognizer import CutTracker, plugins
from yyzj.ingest.recognizer import registry as recognition_registry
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


def _is_decision_boundary(cfg: Config, rows: list[dict]) -> bool:
    """当前采集分钟是否落在判断周期边界；识别模型只在边界重建。"""
    if not rows:
        return False
    try:
        stamp = datetime.fromisoformat(str(rows[0].get("采集时间")))
    except (TypeError, ValueError):
        return False
    minutes = int(getattr(cfg.recognizer, "decision_minutes", 5) or 5)
    return stamp.minute % minutes == 0


async def _maybe_reload_recognizer(rt, cfg: Config, recognizer, run, rows, publish=None) -> object:
    """启用新识别模型后，在下一个判断周期边界重建识别服务。

    识别状态文件不变，所以预热窗口、刀号和方向都会沿用；加载失败时保留旧模型。
    """
    event = getattr(rt, "recognizer_reload", None)
    if event is None or not event.is_set() or not _is_decision_boundary(cfg, rows):
        return recognizer
    event.clear()
    # 与刀号标定、摄入用同一把锁：构造新识别器期间标定若落在旧实例上，会被新实例覆盖而丢失；
    # 两个实例也可能同时写同一个 state 临时文件。
    async with (getattr(rt, "ingest_lock", None) or contextlib.nullcontext()):
        try:
            numbering = await run(recognizer.numbering_snapshot)
            fresh = await run(make_recognizer, cfg, True, numbering,
                              getattr(rt, "db", None))
        except Exception as exc:
            err = {"msg": f"识别模型热加载失败，继续使用旧模型：{exc}", "at": _now()}
            # reload_error 一直保留到下一次热加载成功；采集循环每轮清 last_error 时据此还原，
            # 否则提示一分钟后就消失，现场不知道新模型其实没生效
            rt.opc_update(last_error=err["msg"], last_error_at=err["at"], reload_error=err)
            log.exception("face=%s 识别模型热加载失败，继续使用旧模型", rt.face_id)
            if publish is not None:
                _loop_alert(rt, publish, f"【识别器】识别模型热加载失败，继续使用旧模型：{exc}")
            return recognizer
        rt.recognizer = fresh
    rt.opc_update(reload_error=None)
    log.info("face=%s 识别模型已热加载，刀号从 %s 继续",
             rt.face_id, numbering.get("next_cut_no"))
    return fresh


def make_recognizer(cfg: Config, maintenance_enabled: bool = True,
                    numbering: dict | None = None, db=None) -> CutTracker:
    """按面配置的识别器 ID 构造识别服务；识别器目录缺失/加载失败时抛 UnknownRecognizer。"""
    r = cfg.recognizer
    if r is None:
        raise RuntimeError(f"工作面 {cfg.face.id} 缺少 [recognizer] 配置")
    spec = plugins.of_cfg(cfg)
    model, meta, source = recognition_registry.resolve_model(cfg, db)
    state = cfg.path(r.state)
    if model is not None and not model.is_file():
        raise FileNotFoundError(f"切刀识别模型不存在：{model}")
    warning = recognition_registry.support_warning(cfg, meta)
    if warning:
        log.warning("face=%s %s", cfg.face.id, warning)
    log.info("face=%s 识别器 %s（%s）；识别模型 %s（%s）", cfg.face.id, spec.id, spec.title,
             model or "无", source)
    svc = spec.load_plugin().create_service(
        cfg, model_path=model, state_file=state, maintenance_enabled=maintenance_enabled)
    # 逐刀快照这类识别器靠“和上一刀比较”判刀：state 丢失时用库里最后一刀的压力补上，
    # 重启后第一帧与最后一刀相同就不会被重复计刀。
    if db is not None and hasattr(svc, "seed"):
        try:
            recent = db.recent_cuts(cfg.face.id, 1)
        except Exception:
            recent = []
        if recent:
            svc.seed(recent[-1].get("values"))
    # 操作员锚点存在库里，优先于旧 state/config；这样停机期间改的锚点重启也生效。
    # 只允许“向前”，避免库里的旧值把已经落盘的事件编号拉回去造成撞号。
    if numbering:
        next_cut = numbering.get("next_cut_no")
        next_dist = numbering.get("next_distance_m")
        current = svc.numbering_snapshot()
        if (next_cut is not None and next_dist is not None
                and int(next_cut) >= int(current["next_cut_no"])):
            svc.set_anchor(int(next_cut), float(next_dist))
    # 编号下限 = 库内末刀 + 1。编号状态只在导入/标定时写，实时出刀不更新它；
    # state 被重置（换识别器）、损坏删除或路径失效时，只靠上面两者会把刀号拉回旧值，
    # 新刀与已入库刀撞号后被 INSERT OR IGNORE 静默丢弃。
    if db is not None:
        _raise_to_db_floor(cfg, svc, db)
    return svc


def _raise_to_db_floor(cfg: Config, svc, db) -> None:
    """识别器下一刀低于“库内末刀 + 1”时抬到该值，距离按末刀距离 + 每刀推进。"""
    try:
        latest = db.recent_cuts(cfg.face.id, 1)
    except Exception:
        log.exception("face=%s 读取库内末刀失败，无法校验识别器刀号下限", cfg.face.id)
        return
    if not latest:
        return
    last = latest[-1]
    floor_cut = int(last["cut_no"]) + 1
    current = svc.numbering_snapshot()
    if int(current["next_cut_no"]) >= floor_cut:
        return
    step = float(cfg.face.step_m)
    if last.get("distance_m") is not None:
        floor_dist = float(last["distance_m"]) + step
    else:
        # 末刀没有距离时按识别器当前编号外推，保持距离与刀号同步前进
        floor_dist = float(current["next_distance_m"]) + (floor_cut - int(current["next_cut_no"])) * step
    log.warning("face=%s 识别器下一刀 %s 低于库内末刀 %s，已抬到第 %s 刀（距离 %.3f m）",
                cfg.face.id, current["next_cut_no"], floor_cut - 1, floor_cut, floor_dist)
    svc.set_anchor(floor_cut, floor_dist)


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


_gate_warned: set[str] = set()


async def _history_imported(rt, run) -> bool:
    """历史是否已入库（库里有刀）。

    历史导入完成前的候选刀一律丢弃：它们按 recognizer.start_cut 从 1 起编号，
    会和随后导入的历史撞号，而 insert_cut 是 INSERT OR IGNORE，撞号会静默丢历史。
    采集与 opc_minutes 照常进行，只暂停“计刀”。
    """
    db = getattr(rt, "db", None)
    if db is None:
        return True
    try:
        return int(await run(db.max_cut, rt.face_id)) > 0
    except Exception:
        # 读库失败时不要吞掉真实刀，维持原有行为。
        return True


def _demo_mismatch(rt, recognizer, events: list[dict], mock_cut: int | None) -> list[dict]:
    """演示面核对 mock 进度：原表刀号与面要编的刀号不一致的候选刀撤销，不写库。

    mock 被手工从错误的刀号重启时（例如面已到 411，mock 又从 401 放），
    不核对就会把第 401 刀的压力记成“第 411 刀”，污染面库。
    mock_cut 为 None（老 mock 没有该节点 / 本轮恰好换刀）时不核对。
    """
    if mock_cut is None:
        return events
    kept = []
    for event in events:
        cut_no = int(event.get("相对刀数", 0))
        if cut_no == int(mock_cut):
            _demo_update(rt, mock_cut=int(mock_cut), mismatch=None)
            kept.append(event)
            continue
        if hasattr(recognizer, "discard_event"):
            recognizer.discard_event(cut_no)
        message = (f"mock 当前回放原表第 {mock_cut} 刀，但工作面下一刀是第 {cut_no} 刀，"
                   f"已忽略这一刀；请用 --start-cut {cut_no} 重启 mock")
        _demo_update(rt, mock_cut=int(mock_cut), mismatch=message)
        log.warning("face=%s %s", rt.face_id, message)
    return kept


def _demo_update(rt, **changes) -> None:
    state = dict(rt.opc_snapshot().get("demo") or {})
    state.update(changes)
    rt.opc_update(demo=state)


async def _ingest_cycle(rt, cfg: Config, run, recognizer, publish, frame,
                        mock_cut: int | None = None) -> int:
    """采集一轮 + 消费新增候选刀；整段持有 ingest_lock。

    锚点/回溯重编号接口也拿同一把锁，保证不会出现“改号改到一半又来了新刀”。
    mock_cut：演示面本轮读到的 mock 原表刀号（非演示面为 None）。
    """
    lock = getattr(rt, "ingest_lock", None)

    async def body() -> int:
        await run(recognizer.ingest, frame, False)
        events = recognizer.take_new_events()
        if not events:
            return 0
        if not await _history_imported(rt, run):
            # 直接从 state 删除（不只是标记已交付）：否则 state 留着候选刀，
            # 随后导入历史改起始刀号/距离会被“已有候选刀”校验拦下。
            drop = getattr(recognizer, "drop_event", None)
            for e in events:
                cut_no = int(e.get("相对刀数", 0))
                if drop is None or not await run(drop, cut_no):
                    await run(recognizer.mark_event_delivered, cut_no)
            if rt.face_id not in _gate_warned:
                _gate_warned.add(rt.face_id)
                log.info("face=%s 历史数据尚未导入，暂停计刀（采集与分钟证据照常）", rt.face_id)
            return 0
        events = _demo_mismatch(rt, recognizer, events, mock_cut)
        done = 0
        for e in events:
            try:
                await _ingest_event(rt, cfg, recognizer, run, publish, e,
                                    origin="opcua", swallow=False)
            except asyncio.CancelledError:
                raise
            except Exception:
                # 写库失败（库被锁、磁盘满…）：这一刀及之后的刀退回队列，下个周期按原顺序重试。
                # 后面的刀不能先入库，否则库里跳号；也不必断开 OPC 重连。
                failed_no = int(e.get("相对刀数", 0))
                requeue = getattr(recognizer, "requeue_from", None)
                if requeue is not None:
                    requeue(failed_no)
                count = _ingest_failures[rt.face_id] = _ingest_failures.get(rt.face_id, 0) + 1
                log.exception("face=%s 第 %s 刀写库失败（连续第 %d 次），下个采集周期按原顺序重试",
                              rt.face_id, failed_no, count)
                if count == 3 or count % 60 == 0:
                    _loop_alert(rt, publish, f"【采集】第 {failed_no} 刀连续 {count} 次写库失败，"
                                             f"后续刀已暂缓入库；请检查磁盘空间与数据库占用")
                return done
            done += 1
        _ingest_failures.pop(rt.face_id, None)
        return done

    if lock is None:
        return await body()
    async with lock:
        return await body()


# 原始分钟证据保留天数按面配置（source.minutes_keep_days，默认 90 天）；
# 每 6 小时清一次即可，不必每分钟扫表。
DEFAULT_MINUTES_KEEP_DAYS = 90
_PRUNE_EVERY_SECONDS = 6 * 3600
_last_prune: dict[str, float] = {}


def _minute_key(stamp: str) -> str:
    """把采集时间压到整分钟：opc_minutes 的主键是 (face_id, minute)。

    同一分钟内多轮采集按 upsert 覆盖，保留最后一轮；这样 90 天的行数可预测
    （每天 1440 行），也不会因为秒级散点让趋势图出现锯齿。
    """
    text = str(stamp or "").strip()
    if len(text) >= 16:
        return text[:16] + ":00"
    return text


async def _persist_minutes(rt, cfg: Config, rows: list[dict], run=None) -> None:
    """把一轮采集压成"每分钟一行"落盘，供事后核对漏检/误检。

    只做证据留存，不参与计刀；失败不影响采集主链路。
    """
    db = getattr(rt, "db", None)
    if db is None or not rows:
        return
    stamp = _minute_key(rows[0].get("采集时间"))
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
    keep_days = int(getattr(cfg.source, "minutes_keep_days", DEFAULT_MINUTES_KEEP_DAYS)
                    or DEFAULT_MINUTES_KEEP_DAYS)
    cutoff = (datetime.now() - timedelta(days=max(1, keep_days))).strftime("%Y-%m-%d %H:%M:%S")
    try:
        if run is not None:
            await run(db.prune_minutes, rt.face_id, cutoff)
        else:
            db.prune_minutes(rt.face_id, cutoff)
    except Exception:
        log.exception("face=%s 清理过期分钟证据失败", rt.face_id)


def _live_payload(cfg: Config, recognizer, rows: list[dict]) -> dict | None:
    """把一轮 OPC 采集压成“当前这一刀各支架的实测轮廓”。

    大屏的实测曲线此前只在切刀完成时刷新，一刀可能要几十分钟，现场看起来
    像“曲线不动”。这里按采集周期推送一次当前读数，前端把它作为实时曲线显示；
    历史/建模仍只使用 ingest_cut 落库的完整刀，不受影响。

    刀号口径：live 的 cut_no 是“当前刀 K”，即识别内核 next_cut_no − 1。
    识别内核刚确认第 K 刀后 next_cut_no 就已指向 K+1，但之后的实时数据
    （卸载、移架等过程）仍属于第 K 刀，标成“第 K+1 刀采集中”会多标一刀。
    distance_m 同理取当前刀的推进距离 = next_distance_m − step；
    （也可以取识别内核最后一条事件的距离，两者等价，这里选不依赖事件结构的算法。）
    """
    n = int(cfg.face.n_supports)
    by_index = {}
    for row in rows:
        try:
            by_index[int(row.get("支架编号"))] = row
        except (TypeError, ValueError):
            continue
    values: list[float | None] = []
    for index in range(1, n + 1):
        raw = by_index.get(index, {}).get("左前立柱压力")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = None
        values.append(value if value is not None and math.isfinite(value) else None)
    if not any(value is not None for value in values):
        return None
    numbering: dict = {}
    if recognizer is not None and hasattr(recognizer, "numbering_snapshot"):
        try:
            numbering = recognizer.numbering_snapshot() or {}
        except Exception:
            numbering = {}
    next_cut = numbering.get("next_cut_no")
    current_cut = (int(next_cut) - 1) if next_cut is not None else None
    step = float(cfg.face.step_m)
    next_dist = numbering.get("next_distance_m")
    # 当前刀 K 的推进距离；next_distance 缺失时保持 None，前端回退到库内末刀距离。
    current_dist = (float(next_dist) - step) if (next_dist is not None and current_cut is not None) else None
    return {
        "values": values,
        "at": rows[0].get("采集时间"),
        "cut_no": current_cut,
        "distance_m": current_dist,
    }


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
        await run(recognizer.mark_event_delivered, int(event.get("相对刀数", 0)))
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
    await run(recognizer.mark_event_delivered, cut["cut_no"])
    return len(msgs)


async def _replay_events(rt, cfg: Config, recognizer, run, publish) -> None:
    """启动补偿：state 已落盘但 DB 还没有的候选刀重新走 ingest_cut。"""
    if getattr(rt, "db", None) is None or not hasattr(recognizer, "replayable_events"):
        return
    if not await _history_imported(rt, run):
        log.info("face=%s 历史数据尚未导入，跳过启动重放", rt.face_id)
        return
    try:
        existing = await run(rt.db.cut_nos, rt.face_id)
        # DB 里已存在的先标记为已交付；随后只重放真正缺口的刀。
        if hasattr(recognizer, "mark_existing_delivered"):
            await run(recognizer.mark_existing_delivered, existing)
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


async def _pause(rt, cfg: Config, reader: OpcUaReader, recognizer: CutTracker,
                 clock: OpcClock, run) -> None:
    """（已废弃）保留函数名供外部调用方兼容；检修期间现在继续采集，不再断开 OPC。"""
    await run(recognizer.pause_for_maintenance)
    rt.opc_update(maintenance_paused=True, paused_at=_now(), clock=clock.snapshot())
    log.info("face=%s 进入检修（继续采集、不新增候选刀）", rt.face_id)


async def _setup_demo(rt, cfg: Config, reader, run) -> dict | None:
    """演示面：按面库历史推算节奏，注入采集客户端；非演示面返回 None 并清掉 demo 状态。"""
    if not demo_pace.is_demo(cfg.source):
        rt.opc_update(demo=None)
        return None
    db = getattr(rt, "db", None)
    try:
        times = await run(db.cut_times, rt.face_id) if db is not None else []
    except Exception:
        log.exception("face=%s 读取历史刀时间失败，演示节奏用兜底间隔", rt.face_id)
        times = []
    plan = demo_pace.plan(cfg.source, times)
    reader.configure_demo(plan["clock_start"], plan["time_step_seconds"],
                          demo_pace.cut_index_node_id(cfg.source.namespace_index))
    rt.opc_update(demo={
        "cut_seconds": plan["cut_seconds"],
        "refresh_seconds": plan["refresh_seconds"],
        "interval_seconds": plan["interval_seconds"],
        "time_step_seconds": round(plan["time_step_seconds"], 3),
        "clock_start": (plan["clock_start"].strftime("%Y-%m-%d %H:%M:%S")
                        if plan["clock_start"] else None),
        "mock_cut": None,
        "mock_state": None,
        "mismatch": None,
    })
    log.info("face=%s 演示节奏：每 %.3g 秒一刀，采集 %.3g 秒/次，业务刀间隔 %.0f 秒，"
             "时钟步进 %.1f 秒/次，起点 %s", rt.face_id, plan["cut_seconds"],
             plan["refresh_seconds"], plan["interval_seconds"], plan["time_step_seconds"],
             plan["clock_start"])
    return plan


def _take_jump(clock) -> dict | None:
    """取走时钟跳变记录（老/测试时钟没有该方法时视为无跳变）。"""
    fn = getattr(clock, "take_jump", None)
    return fn() if callable(fn) else None


def _settle_error(rt) -> None:
    """一轮采集成功后清理 last_error；识别模型热加载失败的提示保留，直到下一次热加载成功。"""
    snapshot = rt.opc_snapshot() if hasattr(rt, "opc_snapshot") else {}
    err = snapshot.get("reload_error") if isinstance(snapshot, dict) else None
    if err:
        rt.opc_update(last_error=err["msg"], last_error_at=err["at"])
    else:
        rt.opc_update(last_error=None, last_error_at=None)


def _warmup_alert(rt, publish, recognizer, state: dict) -> None:
    """识别窗口预热状态变化时提示：进入预热（断线/停机后）与预热完成。

    state: {"ready": None|bool}；第一次评估只记录基线（启动时已就绪不提示）。
    """
    status_fn = getattr(recognizer, "warmup_status", None)
    status = status_fn() if callable(status_fn) else None
    if not status:
        return
    ready = bool(status["ready"])
    previous = state.get("ready")
    state["ready"] = ready
    if previous is None or previous == ready:
        return
    svc = getattr(rt, "svc", None)
    if svc is None or not hasattr(svc, "_alert"):
        return
    if ready:
        msg = "【识别器】识别窗口预热完成，已恢复判刀"
        level = 0
    else:
        hours = status["need_minutes"] / 60.0
        msg = (f"【识别器】识别窗口需要重新预热（有效 {status['effective']}/{status['warmup']} 个判断周期），"
               f"约 {hours:.1f} 小时后恢复判刀；期间到来的刀不会被识别，请留意漏刀并用刀号标定补记")
        level = 1
    try:
        publish(svc._alert(level, "recognizer", msg), origin="opcua", face_id=rt.face_id)
    except Exception:
        log.exception("face=%s 推送预热提示失败", rt.face_id)
    log.warning("face=%s %s", rt.face_id, msg) if level else log.info("face=%s %s", rt.face_id, msg)


def _behind_recognizer(recognizer, rows) -> bool:
    """本轮采集分钟早于识别器已处理的分钟（服务器时间回拨）：不再覆盖已有的分钟证据。

    同一分钟内的多轮采集不算（仍按 upsert 保留最后一轮）。
    """
    try:
        last = (getattr(recognizer, "st", None) or {}).get("last_minute")
        stamp = _minute_key(rows[0].get("采集时间"))
        return bool(last and stamp and stamp[:16] < str(last)[:16])
    except Exception:
        return False


def _clock_jump_alert(rt, publish, jump: dict) -> None:
    seconds = float(jump["seconds"])
    minutes = abs(seconds) / 60.0
    if seconds < 0:
        msg = (f"【OPC 时间】服务器时间向后回拨约 {minutes:.0f} 分钟（{jump['at']}）：回拨期间到追回原时间点之前"
               f"不会判刀，已有的分钟证据不会被覆盖；请核对服务器校时，必要时用刀号标定补记漏掉的刀")
    else:
        msg = (f"【OPC 时间】服务器时间向前跳变约 {minutes:.0f} 分钟（{jump['at']}）：识别窗口会出现空档，"
               f"请核对服务器校时")
    log.warning("face=%s %s", rt.face_id, msg)
    rt.opc_update(clock_jump={"seconds": seconds, "at": jump["at"]})
    _loop_alert(rt, publish, msg)


_ingest_failures: dict[str, int] = {}     # 每面连续写库失败次数


def _loop_alert(rt, publish, msg: str) -> None:
    """采集任务的严重问题：写持久化告警并推送；告警本身失败不影响原有错误处理。"""
    svc = getattr(rt, "svc", None)
    if svc is None or not hasattr(svc, "_push_alert"):
        return
    try:
        alert = svc._push_alert(2, "opc", msg, persist=True)
        publish([("alert", alert)], origin="opcua", face_id=rt.face_id)
    except Exception:
        log.exception("face=%s 推送启动告警失败", rt.face_id)


def _recovery_alert(rt, recognizer, publish) -> None:
    """state 主文件损坏、已从备份恢复：提示现场核对最近一刀的刀号。"""
    if getattr(recognizer, "state_source", None) == "backup":
        _loop_alert(rt, publish, "【识别器】state 主文件损坏或缺失，已从备份恢复；"
                                    "最近一次写入可能丢失，请核对当前刀号")


async def opcua_face_loop(rt, registry, hub, publish, run):
    """每个 OPC UA 工作面一个任务；断线自动重连，不阻塞其他面。"""
    cfg = rt.cfg
    rt.opc_update(task_running=True, startup_ok=None, startup_error=None)
    try:
        # 检修期间继续采集：由识别内核按行时间门控，禁止新增候选刀（Q35=B）。
        db = getattr(rt, "db", None)
        numbering = await run(db.get_numbering, rt.face_id) if db is not None else None
        recognizer = await run(make_recognizer, cfg, True, numbering, db)
        rt.recognizer = recognizer
        _recovery_alert(rt, recognizer, publish)
    except Exception as exc:
        rt.opc_update(connected=False, last_error=str(exc), last_error_at=_now(),
                      startup_ok=False, startup_error=str(exc), task_running=False)
        log.exception("OPC UA 面 %s 识别内核初始化失败", rt.face_id)
        # 该面从此不采集，必须让大屏看到（不只是状态字段里的 startup_error）
        _loop_alert(rt, publish, f"【识别器】初始化失败，本面已停止计刀：{exc}")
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
            clear_live()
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
    # mock 演示允许压到 0.2 秒/次读取（加速出刀）；现场面仍强制 >= 1 秒。
    floor = 0.2 if str(getattr(cfg.source, "tag", "") or "") == "mock" else 1.0
    interval = max(floor, float(cfg.source.refresh_seconds))
    demo = await _setup_demo(rt, cfg, reader, run)
    if demo is not None:
        interval = max(floor, float(demo["refresh_seconds"]))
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

    def clear_live() -> None:
        """断开连接时通知大屏收起“实时”曲线，避免把最后一次读数当成仍在线。"""
        if rt.opc_snapshot().get("live") is None:
            return
        rt.opc_update(live=None)
        publish([("live", None)], origin="opcua-live", face_id=rt.face_id)

    # 非连接类的持续性异常（识别器/写库故障）每次都会触发重连；重连成功会清掉 last_error，
    # 界面上的报错一闪而过。sticky_error 一直保留到一个完整采集周期成功为止。
    sticky_error: dict | None = None
    consecutive_errors = 0
    warm_state: dict = {"ready": None}
    try:
        while True:
            try:
                await reader.connect()
                rt.opc_update(connected=True,
                              last_error=sticky_error["msg"] if sticky_error else None,
                              last_error_at=sticky_error["at"] if sticky_error else None)
                await clock.sync(reader)
                _take_jump(clock)           # 重连后的首次同步不算跳变（断线期间时钟本来就在走）
                rt.opc_update(clock=clock.snapshot())
                in_maintenance = False
                next_due = time.monotonic()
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
                    jump = _take_jump(clock)
                    if jump:
                        _clock_jump_alert(rt, publish, jump)
                        await open_gap("clock_jump")
                    if _tz_suspect(clock):
                        # 时区错标会把检修窗整体平移，宁可暂停计刀也不写错时间
                        rt.opc_update(
                            last_error="OPC 服务器时间与本机相差整小时，疑似时区错标；"
                                       "已暂停计刀，请核对服务器时区/校时", last_error_at=_now())
                        await open_gap("tz_suspect")
                    elif rows:
                        rt.opc_update(last_read_at=_now())
                        if sticky_error is None:
                            _settle_error(rt)
                        recognizer = await _maybe_reload_recognizer(
                            rt, cfg, recognizer, run, rows, publish)
                        if not _behind_recognizer(recognizer, rows):
                            await _persist_minutes(rt, cfg, rows, run)
                        frame = pd.DataFrame(rows)
                        mock_cut = getattr(reader, "last_demo_cut_index", None) if demo else None
                        if demo:
                            _demo_update(rt, mock_state=getattr(reader, "last_demo_state", None))
                        recognizer.external_gate = paused      # 含手动“恢复计刀”，识别器不再自行判断
                        added = await _ingest_cycle(rt, cfg, run, recognizer, publish, frame,
                                                    mock_cut=mock_cut)
                        _warmup_alert(rt, publish, recognizer, warm_state)
                        if sticky_error is not None or consecutive_errors:
                            sticky_error, consecutive_errors = None, 0
                            _settle_error(rt)
                        live = _live_payload(cfg, recognizer, rows)
                        if live is not None:
                            # 每个采集周期推送一次当前支架压力轮廓：大屏实测曲线据此实时刷新
                            rt.opc_update(live=live)
                            publish([("live", live)], origin="opcua-live", face_id=rt.face_id)
                        log.debug("face=%s OPC 采集 %d 行，新增候选刀 %d 条",
                                  rt.face_id, len(rows), added)
                        await close_gap()
                    next_due += interval
                    delay = next_due - time.monotonic()
                    if delay < 0:                      # 本轮超时：从现在重新计时，不连续补读
                        next_due, delay = time.monotonic(), 0.0
                    woke_reconnect = await _wake_or_sleep(rt, delay)
                    if time.monotonic() < next_due - 0.5:
                        next_due = time.monotonic()    # 被检修/重连事件提前唤醒：节拍重新对齐
                    if woke_reconnect:
                        # 手动“重连 OPC”：关闭当前连接，回到外层重新 connect。
                        rt.opc_update(connected=False)
                        await reader.close()
                        break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                rt.opc_update(connected=False, last_error=str(exc), last_error_at=_now(),
                              clock=clock.snapshot())
                clear_live()
                await open_gap(str(exc)[:200])
                connection_error = isinstance(exc, (ConnectionError, TimeoutError, OSError))
                if not connection_error:
                    consecutive_errors += 1
                    sticky_error = {"msg": str(exc) or exc.__class__.__name__, "at": _now()}
                    if consecutive_errors == 3 or consecutive_errors % 120 == 0:
                        _loop_alert(rt, publish, f"【采集】连续 {consecutive_errors} 次异常，仍在重试："
                                                 f"{sticky_error['msg']}")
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
