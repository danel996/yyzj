"""FastAPI 应用：HTTP API（/api/v1）、WebSocket（/ws/realtime）、托管大屏 web/。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from yyzj.config import Config
from yyzj.core import bundle
from yyzj.core.algorithms import ALGORITHMS, DEFAULT_MAIN, enabled_algorithms
from yyzj.server.faces import FaceRegistry
from yyzj.server.hub import Hub, message
from yyzj.server.opc_tasks import OpcTasks
from yyzj.storage.db import to_json_values

log = logging.getLogger("yyzj")
PING_SECONDS = 30
EVENTS_SECONDS = 2

# 卡顿排查阈值：后台任务/HTTP 请求超过该毫秒数就留一条 WARNING；
# 事件循环延迟超过该秒数说明有同步代码（或 GIL 被推理长期占用）堵住了推送。
SLOW_MS = 1000.0
LOOP_MONITOR_SECONDS = 1.0
LOOP_LAG_WARN_SECONDS = 1.0


# ---------- 请求体 ----------
class HistoryCut(BaseModel):
    values: list[float | None]
    cut_time: str | None = None


class PredictReq(BaseModel):
    """对外固定预测下一刀（horizon=1）；多步递推仅作内部研究能力（见 README 2.3）。"""

    supports: list[int] | None = Field(None, description="支架号（从 1 开始），为空返回全部")
    history: list[HistoryCut] | None = Field(None, description="按时间升序的历史刀，为空使用库中最新数据")


class ApproveReq(BaseModel):
    exclude_supports: list[int] | None = Field(None, description="为空保留质检自动剔除结果，传数组则整体替换")
    reason: str | None = None


class RejectReq(BaseModel):
    reason: str = Field(..., min_length=1)


class BatchApproveReq(BaseModel):
    cut_nos: list[int] = []
    all_pending: bool = False


class BatchRejectReq(BaseModel):
    cut_nos: list[int] = []
    all_pending: bool = False
    reason: str | None = None


class SettingsReq(BaseModel):
    review_mode: Literal["hybrid", "manual"] | None = None
    auto_promote: bool | None = None
    train_every_n_cuts: int | None = Field(None, ge=1, le=1000)
    warn_mpa: float | None = Field(None, gt=0, lt=100)
    danger_mpa: float | None = Field(None, gt=0, lt=100)
    # 面板勾选的算法集合（全局共享）；至少 1 个，且必须是已注册算法
    algorithms: list[str] | None = None


class TrainReq(BaseModel):
    mode: Literal["finetune", "full"] = "finetune"
    # 缺省取 config.toml [algorithm] 启用的第一个算法
    algorithm: str | None = None


def _cut_summary(c: dict) -> dict:
    qc = c["qc"] or {}
    issues = qc.get("issues", [])
    return {k: c[k] for k in ("cut_no", "distance_m", "cut_time", "status", "source", "reviewer", "reviewed_at",
                              "reason", "excluded")} | {
        "issues": [i["rule"] for i in issues],
        "issues_detail": [{"rule": i["rule"], "count": len(i.get("supports") or []),
                           "supports": i.get("supports") or []} for i in issues],
        "bad_supports": qc.get("bad_supports", []),
        "review_reason": qc.get("review_reason")}


def create_app(cfg: Config, source=None, background: bool = True, no_ingest: bool = False) -> FastAPI:
    hub = Hub()
    registry = FaceRegistry(cfg, source_override=source, no_ingest=no_ingest)
    default_rt = registry.default

    def publish(msgs, origin="", face_id=None):
        fid = face_id or registry.default_face
        for t, d in msgs:
            hub.publish(fid, t, d)
        if msgs:
            log.debug("推送 %d 条消息（face=%s%s）：%s", len(msgs), fid,
                      f"，来自 {origin}" if origin else "", "、".join(t for t, _ in msgs))

    async def run(fn, *a):
        return await asyncio.to_thread(fn, *a)

    opc_tasks = OpcTasks(registry, hub, publish, run)

    async def loop(fn, seconds, face_id):
        rt = registry.get(face_id)
        name = getattr(fn, "__name__", str(fn))
        while True:
            t0 = time.perf_counter()
            try:
                # 耗时含线程池排队：推理线程被占满时，任务会在 to_thread 队列里等待
                msgs = await run(fn)
                elapsed = (time.perf_counter() - t0) * 1000
                if elapsed >= SLOW_MS:
                    log.warning("后台任务 %s（face=%s）耗时 %.0f ms，产出 %d 条消息",
                                name, face_id, elapsed, len(msgs))
                publish(msgs, origin=name, face_id=face_id)
            except Exception:
                elapsed = (time.perf_counter() - t0) * 1000
                log.exception("后台任务出错：%s（face=%s，运行 %.0f ms）", name, face_id, elapsed)
            await asyncio.sleep(seconds)

    async def pinger():
        while True:
            await asyncio.sleep(PING_SECONDS)
            log.debug("心跳推送：在线客户端 %d", hub.count)
            hub.publish_all("ping", {"clients": hub.count})

    async def monitor_loop():
        """事件循环延迟监控。"""
        while True:
            t0 = time.perf_counter()
            await asyncio.sleep(LOOP_MONITOR_SECONDS)
            lag = (time.perf_counter() - t0) - LOOP_MONITOR_SECONDS
            if lag >= LOOP_LAG_WARN_SECONDS:
                log.warning("事件循环被阻塞 %.0f ms：期间 WebSocket 推送与 HTTP 响应都会延迟，"
                            "请对照同一时刻的推理/拉取日志", lag * 1000)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        t_start = time.perf_counter()
        for rt in registry.all():
            log.info("服务启动：face=%s（%s），%d 台支架；算法 %s；数据源 %s；本地库 %s",
                     rt.face_id, rt.cfg.face.name or "-", rt.cfg.face.n_supports,
                     "、".join(enabled_algorithms(rt.cfg)) or "无",
                     "OPC UA", rt.cfg.db_path)
            await run(rt.svc.reload_model)
            if rt.svc.model is not None and rt.svc.latest_prediction is None:
                with contextlib.suppress(Exception):
                    await run(rt.svc.refresh_prediction)
        log.info("服务初始化完成，用时 %.0f ms", (time.perf_counter() - t_start) * 1000)
        tasks = []
        if background:
            tasks = [asyncio.create_task(pinger()), asyncio.create_task(monitor_loop())]
            if not no_ingest:
                for rt in registry.all():
                    tasks.append(asyncio.create_task(loop(rt.svc.poll_events, EVENTS_SECONDS, rt.face_id)))
                    if rt.source is not None:
                        # 仅测试注入的 source；生产数据由 OPC UA 后台任务采集。
                        tasks.append(asyncio.create_task(
                            loop(rt.svc.poll_source, 2.0, rt.face_id)))
                if cfg.app.opc_mode == "all":
                    await opc_tasks.start_all(registry.face_ids)
                else:
                    await opc_tasks.start(registry.default_face)
                log.info("OPC 连接模式：%s，当前连接 %s", cfg.app.opc_mode,
                         "、".join(opc_tasks.active_ids()) or "无")
        yield
        await opc_tasks.stop_all()
        for t in tasks:
            t.cancel()
        registry.close()

    app = FastAPI(title="工作面矿压预测服务", version="1.0", lifespan=lifespan)
    app.state.svc, app.state.hub, app.state.registry = default_rt.svc, hub, registry
    app.state.opc_tasks = opc_tasks

    @app.middleware("http")
    async def _http_timing(request, call_next):
        """慢请求留痕：/surface 会触发多步递推，卡顿时应能直接定位到接口。"""
        t0 = time.perf_counter()
        response = await call_next(request)
        elapsed = (time.perf_counter() - t0) * 1000
        if request.url.path.startswith("/api/"):
            if elapsed >= SLOW_MS:
                log.warning("慢请求 %.0f ms：%s %s%s", elapsed, request.method, request.url.path,
                            f"?{request.url.query}" if request.url.query else "")
            else:
                log.debug("请求完成 %.0f ms：%s %s", elapsed, request.method, request.url.path)
        response.headers["X-Process-Time-Ms"] = f"{elapsed:.0f}"
        return response

    if cfg.server.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cfg.server.allowed_origins, allow_methods=["*"],
                           allow_headers=["*"])
    api = APIRouter(prefix="/api/v1")

    def face_dep(face: str | None = Query(None, description="工作面 id；缺省用 default_face")) -> str:
        try:
            return registry.resolve(face)
        except KeyError:
            raise HTTPException(404, f"未知工作面：{face}") from None

    def rt_dep(face_id: str = Depends(face_dep)):
        return registry.get(face_id)

    # ---------- 工作面列表 / 状态 / 预测 / 数据 ----------
    @api.get("/faces")
    async def faces():
        return registry.info()

    @api.post("/faces/activate")
    async def faces_activate(face: str = Query(..., description="要激活的工作面 id")):
        """切换当前工作面；active 模式下会停旧 OPC 连接、启动新连接。"""
        fid = face_dep(face)
        mode = cfg.app.opc_mode
        active: list[str] = []
        if background and not no_ingest:
            if mode == "active":
                active = await opc_tasks.activate(fid)
            else:
                await opc_tasks.start(fid)
                active = opc_tasks.active_ids()
        registry.default_face = fid
        cfg.app.default_face = fid
        log.info("切换工作面：%s（opc_mode=%s，当前连接 %s）",
                 fid, mode, "、".join(active) or "无")
        return {"face": fid, "opc_mode": mode, "active": active}

    @api.post("/faces/reload")
    async def faces_reload():
        # 首版先返回提示；完整热重载在后续实现
        return {"faces": registry.info(), "reloaded": False,
                "opc_mode": cfg.app.opc_mode,
                "active": opc_tasks.active_ids(),
                "message": "首版请重启 serve 使新增/删除的 profile 生效"}
    @api.get("/healthz")
    async def healthz():
        return {"ok": True, "model_loaded": default_rt.svc.model is not None,
                "faces": registry.face_ids}

    @api.get("/status")
    async def status(rt=Depends(rt_dep)):
        return await run(rt.svc.status)

    @api.post("/predict")
    async def predict(req: PredictReq, algorithm: str | None = Query(None), rt=Depends(rt_dep)):
        n = rt.cfg.face.n_supports
        enabled = enabled_algorithms(rt.cfg)
        algorithm = algorithm or (enabled[0] if enabled else DEFAULT_MAIN)
        if algorithm not in ALGORITHMS:
            raise HTTPException(404, f"未注册的算法：{algorithm}")
        if algorithm not in enabled:
            raise HTTPException(404, f"算法未启用：{algorithm}（见 config.toml [algorithm]）")
        sup = req.supports or list(range(1, n + 1))
        if any(not 1 <= s <= n for s in sup):
            raise HTTPException(422, f"支架号需在 1–{n}")
        lo = hi = None
        try:
            if req.history:
                if any(len(h.values) != n for h in req.history):
                    raise HTTPException(422, f"history 每刀需要 {n} 个支架读数")
                y, ver = await run(rt.svc.predict_from_history, [h.model_dump() for h in req.history], algorithm, 1)
                base = None
            else:
                y, last, ver, lo, hi = await run(rt.svc.predict_from_db, algorithm, 1)
                base = last["cut_no"]
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409, str(e))
        idx = [s - 1 for s in sup]
        out = {"algorithm": algorithm, "model_version": ver, "base_cut": base,
               "target_cut": None if base is None else base + 1,
               "supports": sup, "values": to_json_values(y[0][idx])}
        if lo is not None:
            out["lo"] = to_json_values(lo[idx])
            out["hi"] = to_json_values(hi[idx])
        return out

    @api.get("/predict/latest")
    async def predict_latest(rt=Depends(rt_dep)):
        if rt.svc.latest_prediction is None:
            raise HTTPException(404, "暂无预测")
        return rt.svc.latest_prediction

    @api.get("/cuts")
    async def cuts(from_cut: int | None = None, to_cut: int | None = None,
                   limit: int = Query(200, ge=1, le=2000), rt=Depends(rt_dep)):
        # 未给范围时返回最近 limit 刀
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, from_cut, to_cut,
                                                 limit=limit, desc=from_cut is None))
        rows.sort(key=lambda c: c["cut_no"])
        return [{**_cut_summary(c), "values": c["values"]} for c in rows]

    @api.get("/cuts/latest")
    async def cut_latest(rt=Depends(rt_dep)):
        rows = await run(rt.db.recent_cuts, rt.cfg.face.id, 1)
        if not rows:
            raise HTTPException(404, "暂无数据")
        return {**_cut_summary(rows[0]), "values": rows[0]["values"], "qc": rows[0]["qc"]}

    # ---------- 历史数据 ----------
    @api.get("/history/cuts")
    async def history_cuts(limit: int = Query(20000, ge=1, le=200000), rt=Depends(rt_dep)):
        """历史刀列表（不含每刀读数，避免一次传输过大）；详情复用 /review/cuts/{cut_no}。"""
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, limit=limit, desc=True))
        return [_cut_summary(c) for c in rows]

    @api.get("/history/supports/{support}")
    async def history_support(support: int, limit: int = Query(5000, ge=1, le=20000),
                              rt=Depends(rt_dep)):
        """单个支架的历史实测压力序列。"""
        if not 1 <= support <= rt.cfg.face.n_supports:
            raise HTTPException(422, f"支架号需在 1–{rt.cfg.face.n_supports}")
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, limit=limit))
        items = []
        for c in rows:
            values = c.get("values") or []
            items.append({
                "cut_no": c["cut_no"],
                "distance_m": c["distance_m"],
                "cut_time": c["cut_time"],
                "value": values[support - 1] if len(values) >= support else None,
            })
        return {"support": support, "items": items}

    @api.get("/surface")
    async def surface(limit: int = Query(300, ge=20, le=1000),
                      algorithm: str = Query("RF_LSTM"), rt=Depends(rt_dep)):
        """工作面压力分布：历史 N 刀的实测矩阵 + 指定算法的未来 horizon 预测。"""
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, limit=limit, desc=True))
        rows.reverse()
        items = []
        for c in rows:
            items.append({
                "cut_no": c["cut_no"],
                "distance_m": c["distance_m"],
                "cut_time": c["cut_time"],
                "values": c["values"],
                # 预测面板只取 forecast；这里不再逐刀查预测表（100 次查询是切换算法的主要固定开销）
                "predicted": None,
            })
        # 支架数以实际数据长度为准，不依赖配置里的固定值
        n_supports = len(rows[-1]["values"]) if rows else int(rt.cfg.face.n_supports)
        forecast = await run(lambda: rt.svc.surface_forecast(algorithm=algorithm))
        return {"n_supports": n_supports, "items": items, "forecast": forecast}

    @api.get("/alerts")
    async def alerts(rt=Depends(rt_dep)):
        return list(rt.svc.alerts)

    # ---------- 审核 ----------
    @api.get("/review/cuts")
    async def review_list(status: str = "pending", limit: int = Query(200, ge=1, le=2000),
                          rt=Depends(rt_dep)):
        st = ["approved", "auto_approved"] if status == "approved" else status
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, status=st, limit=limit, desc=True))
        return {"pending_count": await run(rt.svc.pending_count), "items": [_cut_summary(c) for c in rows]}

    @api.get("/review/cuts/{cut_no}")
    async def review_detail(cut_no: int, rt=Depends(rt_dep)):
        c = await run(rt.db.get_cut, rt.cfg.face.id, cut_no)
        if c is None:
            raise HTTPException(404, "无此刀")
        prev = await run(rt.db.prev_cuts, rt.cfg.face.id, cut_no, 1)
        preds = await run(rt.db.get_predictions, rt.cfg.face.id, cut_no)
        main = preds.get(DEFAULT_MAIN) or (next(iter(preds.values())) if preds else None)
        return {**_cut_summary(c), "values": c["values"], "qc": c["qc"],
                "prev_values": prev[0]["values"] if prev else None,
                # 保留旧字段（主算法）并新增按算法字典，历史抽屉据此展开预测列
                "predicted_values": main["values"] if main else None,
                "predicted_algorithms": {alg: p["values"] for alg, p in preds.items()}}

    async def _after_review(rt):
        hub.publish(rt.face_id, "review_updated", await run(rt.svc.pending_info))

    @api.post("/review/cuts/{cut_no}/approve")
    async def approve(cut_no: int, req: ApproveReq, rt=Depends(rt_dep)):
        # exclude_supports 不传（null）＝保留质检自动剔除的支架；传数组则整体替换
        try:
            c = await run(rt.svc.review, cut_no, "approve", "大屏", req.exclude_supports, req.reason)
        except KeyError:
            raise HTTPException(404, "无此刀")
        except ValueError as e:
            raise HTTPException(422, str(e))
        await _after_review(rt)
        return _cut_summary(c)

    @api.post("/review/cuts/{cut_no}/reject")
    async def reject(cut_no: int, req: RejectReq, rt=Depends(rt_dep)):
        try:
            c = await run(rt.svc.review, cut_no, "reject", "大屏", None, req.reason)
        except KeyError:
            raise HTTPException(404, "无此刀")
        await _after_review(rt)
        return _cut_summary(c)

    @api.post("/review/batch-approve")
    async def batch_approve(req: BatchApproveReq, rt=Depends(rt_dep)):
        nos = req.cut_nos
        if req.all_pending:
            nos = [c["cut_no"] for c in await run(
                lambda: rt.db.list_cuts(rt.cfg.face.id, status="pending", limit=10 ** 6))]
        done = 0
        for n in nos:
            with contextlib.suppress(KeyError):
                await run(rt.svc.review, n, "approve", "大屏", None, "批量确认")
                done += 1
        await _after_review(rt)
        return {"approved": done}

    @api.post("/review/batch-reject")
    async def batch_reject(req: BatchRejectReq, rt=Depends(rt_dep)):
        nos = req.cut_nos
        if req.all_pending:
            nos = [c["cut_no"] for c in await run(
                lambda: rt.db.list_cuts(rt.cfg.face.id, status="pending", limit=10 ** 6))]
        reason = (req.reason or "").strip() or "批量作废"
        done = 0
        for n in nos:
            with contextlib.suppress(KeyError):
                await run(rt.svc.review, n, "reject", "大屏", None, reason)
                done += 1
        await _after_review(rt)
        return {"rejected": done}
    # ---------- 设置 / 模型 / 训练 ----------
    @api.get("/settings")
    async def get_settings(rt=Depends(rt_dep)):
        return await run(rt.svc.settings)

    @api.put("/settings")
    async def put_settings(req: SettingsReq, rt=Depends(rt_dep)):
        new = {k: v for k, v in req.model_dump().items() if v is not None}
        if "algorithms" in new:
            enabled = enabled_algorithms(rt.cfg)
            picked = [a for a in new["algorithms"] if a in enabled]
            if not picked:
                raise HTTPException(422, "至少保留 1 个已启用算法（见工作面 profile）")
            new["algorithms"] = picked
        merged = {**await run(rt.svc.settings), **new}
        if merged["warn_mpa"] >= merged["danger_mpa"]:
            raise HTTPException(422, "预警阈值需小于危险阈值")
        try:
            merged = await run(rt.svc.put_settings, new)
        except ValueError as e:
            raise HTTPException(422, str(e))
        hub.publish(rt.face_id, "settings_updated", merged)
        return merged

    @api.get("/models")
    async def list_models(algorithm: str | None = None, rt=Depends(rt_dep)):
        if algorithm is not None and algorithm not in ALGORITHMS:
            raise HTTPException(404, f"未注册的算法：{algorithm}")
        active = rt.svc.model_info(algorithm)
        return {"algorithm": algorithm, "active": active["version"] if active else None,
                "items": await run(rt.db.list_versions, rt.cfg.face.id, algorithm)}

    @api.post("/models/{version}/activate")
    async def activate(version: str, rt=Depends(rt_dep)):
        # 清理策略只删权重、保留 meta.json，所以这里要校验模型文件是否齐全
        if not bundle.available(rt.cfg.models_dir, version):
            raise HTTPException(404, f"版本 {version} 的模型文件已清理，不能上线")
        if not await run(rt.db.activate_version, rt.cfg.face.id, version):
            raise HTTPException(404, "版本不存在或不可上线")
        await run(lambda: rt.svc.reload_model(force=True))
        hub.publish(rt.face_id, "model_updated", rt.svc.model_info())
        hub.publish(rt.face_id, "algorithms_updated", rt.svc.algorithms_info())
        publish(await run(rt.svc.refresh_prediction), face_id=rt.face_id)
        return rt.svc.model_info(bundle.algorithm_of(rt.cfg.models_dir, version))

    @api.get("/train/requests")
    async def train_requests(rt=Depends(rt_dep)):
        return await run(rt.db.list_train_requests)

    @api.post("/train")
    async def train(req: TrainReq, rt=Depends(rt_dep)):
        enabled = enabled_algorithms(rt.cfg)
        algorithm = req.algorithm or (enabled[0] if enabled else DEFAULT_MAIN)
        if algorithm not in enabled:
            raise HTTPException(422, f"算法未启用：{algorithm}（见工作面 profile）")
        rid = await run(rt.db.add_train_request, req.mode, "大屏", algorithm)
        hub.publish(rt.face_id, "train_progress", {"stage": "queued", "mode": req.mode,
                                                   "algorithm": algorithm,
                                                   "message": "训练请求已提交，等待训练器处理"})
        return {"id": rid, "status": "queued", "algorithm": algorithm}

    app.include_router(api)

    # ---------- WebSocket ----------
    def origin_ok(ws: WebSocket) -> bool:
        origin = ws.headers.get("origin")
        if not origin or origin in cfg.server.allowed_origins:
            return True
        return urlparse(origin).netloc == ws.headers.get("host")

    @app.websocket("/ws/realtime")
    async def realtime(ws: WebSocket):
        if not origin_ok(ws):
            await ws.close(code=1008)
            return
        try:
            face_id = registry.resolve(ws.query_params.get("face"))
        except KeyError:
            await ws.close(code=1008)
            return
        rt = registry.get(face_id)
        await ws.accept()
        q = hub.add(ws, face_id)
        client = f"{ws.client.host}:{ws.client.port}" if ws.client else "未知"
        log.info("WebSocket 客户端连接：%s（face=%s，在线 %d）", client, face_id, hub.count)
        try:
            t0 = time.perf_counter()
            snap = await run(rt.svc.status)
            latest = await run(rt.db.recent_cuts, rt.cfg.face.id, 1)
            snap.update({"reading": ({**_cut_summary(latest[0]), "values": latest[0]["values"]} if latest else None),
                         "prediction": rt.svc.latest_prediction, "alerts": list(rt.svc.alerts)[:20]})
            await ws.send_text(message("snapshot", snap))
            if (time.perf_counter() - t0) * 1000 >= SLOW_MS:
                log.warning("WebSocket 快照发送耗时 %.0f ms（客户端 %s）",
                            (time.perf_counter() - t0) * 1000, client)

            async def drain():   # 读取客户端消息以便及时发现断线
                while True:
                    await ws.receive_text()

            reader = asyncio.create_task(drain())
            try:
                while True:
                    get = asyncio.create_task(q.get())
                    done, _ = await asyncio.wait({get, reader}, return_when=asyncio.FIRST_COMPLETED)
                    if reader in done:
                        get.cancel()
                        break
                    t0 = time.perf_counter()
                    await ws.send_text(get.result())
                    send_ms = (time.perf_counter() - t0) * 1000
                    if send_ms >= SLOW_MS:
                        log.warning("WebSocket 推送耗时 %.0f ms（客户端 %s，可能是慢客户端）", send_ms, client)
            finally:
                reader.cancel()
        except WebSocketDisconnect as e:
            log.info("WebSocket 客户端断开：%s（code=%s）", client, e.code)
        except RuntimeError:
            log.info("WebSocket 连接已结束：%s", client)
        finally:
            hub.remove(ws)
            log.info("WebSocket 在线客户端 %d", hub.count)

    # ---------- 大屏 ----------
    # 前端工程在 web/（Vite + Vue3 + Element Plus），构建产物为 web/dist。
    # 仓库已不再保留旧版静态页；未构建时只提供 API，启动日志给出构建命令。
    web = cfg.base_dir / "web"
    dist = web / "dist"
    if (dist / "index.html").exists():
        # 最后挂载，避免覆盖 /api 与 /ws
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:
        log.warning("未找到 web/dist，大屏不可用；请先执行：cd web && npm install && npm run build")
    return app
