"""FastAPI 应用：HTTP API（/api/v1）、WebSocket（/ws/realtime）、托管大屏 web/。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from yyzj.config import Config
from yyzj.core import bundle
from yyzj.server.hub import Hub, message
from yyzj.server.service import Service
from yyzj.storage.db import Db, to_json_values

log = logging.getLogger("yyzj")
PING_SECONDS = 30
EVENTS_SECONDS = 2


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


class TrainReq(BaseModel):
    mode: Literal["finetune", "full"] = "finetune"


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


def create_app(cfg: Config, source=None, background: bool = True) -> FastAPI:
    db = Db(cfg.db_path)
    svc = Service(cfg, db, source)
    hub = Hub()

    def publish(msgs):
        for t, d in msgs:
            hub.publish(t, d)

    async def run(fn, *a):
        return await asyncio.to_thread(fn, *a)

    async def loop(fn, seconds):
        while True:
            try:
                publish(await run(fn))
            except Exception:
                log.exception("后台任务出错：%s", getattr(fn, "__name__", fn))
            await asyncio.sleep(seconds)

    async def pinger():
        while True:
            await asyncio.sleep(PING_SECONDS)
            hub.publish("ping", {"clients": hub.count})

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await run(svc.reload_model)
        if svc.model is not None and svc.latest_prediction is None:
            with contextlib.suppress(Exception):
                await run(svc.refresh_prediction)
        tasks = []
        if background:
            tasks = [asyncio.create_task(loop(svc.poll_events, EVENTS_SECONDS)), asyncio.create_task(pinger())]
            if source is not None:
                tasks.append(asyncio.create_task(loop(svc.poll_source, cfg.source.poll_seconds)))
        yield
        for t in tasks:
            t.cancel()
        if source is not None:
            source.close()

    app = FastAPI(title="40109 工作面矿压预测服务", version="1.0", lifespan=lifespan)
    app.state.svc, app.state.hub = svc, hub
    if cfg.server.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cfg.server.allowed_origins, allow_methods=["*"],
                           allow_headers=["*"])
    api = APIRouter(prefix="/api/v1")
    face = cfg.face.id
    # ---------- 状态 / 预测 / 数据 ----------
    @api.get("/healthz")
    async def healthz():
        return {"ok": True, "model_loaded": svc.model is not None}

    @api.get("/status")
    async def status():
        return await run(svc.status)

    @api.post("/predict")
    async def predict(req: PredictReq):
        n = cfg.face.n_supports
        sup = req.supports or list(range(1, n + 1))
        if any(not 1 <= s <= n for s in sup):
            raise HTTPException(422, f"支架号需在 1–{n}")
        try:
            if req.history:
                if any(len(h.values) != n for h in req.history):
                    raise HTTPException(422, f"history 每刀需要 {n} 个支架读数")
                y, ver = await run(svc.predict_from_history, [h.model_dump() for h in req.history], 1)
                base = None
            else:
                y, last, ver = await run(svc.predict_from_db, 1)
                base = last["cut_no"]
        except (RuntimeError, ValueError) as e:
            raise HTTPException(409, str(e))
        return {"model_version": ver, "base_cut": base, "target_cut": None if base is None else base + 1,
                "supports": sup, "values": to_json_values(y[0][[s - 1 for s in sup]])}

    @api.get("/predict/latest")
    async def predict_latest():
        if svc.latest_prediction is None:
            raise HTTPException(404, "暂无预测")
        return svc.latest_prediction

    @api.get("/cuts")
    async def cuts(from_cut: int | None = None, to_cut: int | None = None,
                   limit: int = Query(200, ge=1, le=2000)):
        # 未给范围时返回最近 limit 刀
        rows = await run(lambda: db.list_cuts(face, from_cut, to_cut, limit=limit, desc=from_cut is None))
        rows.sort(key=lambda c: c["cut_no"])
        return [{**_cut_summary(c), "values": c["values"]} for c in rows]

    @api.get("/cuts/latest")
    async def cut_latest():
        rows = await run(db.recent_cuts, face, 1)
        if not rows:
            raise HTTPException(404, "暂无数据")
        return {**_cut_summary(rows[0]), "values": rows[0]["values"], "qc": rows[0]["qc"]}

    # ---------- 历史数据 ----------
    @api.get("/history/cuts")
    async def history_cuts(limit: int = Query(5000, ge=1, le=20000)):
        """历史刀列表（不含 172 个读数，避免一次传输过大）；详情复用 /review/cuts/{cut_no}。"""
        rows = await run(lambda: db.list_cuts(face, limit=limit, desc=True))
        return [_cut_summary(c) for c in rows]

    @api.get("/history/supports/{support}")
    async def history_support(support: int, limit: int = Query(5000, ge=1, le=20000)):
        """单个支架的历史实测压力序列。"""
        if not 1 <= support <= cfg.face.n_supports:
            raise HTTPException(422, f"支架号需在 1–{cfg.face.n_supports}")
        rows = await run(lambda: db.list_cuts(face, limit=limit))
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
    async def surface(limit: int = Query(300, ge=20, le=1000)):
        """围岩压力 3D 颜色映射：最近 N 刀的实测/预测矩阵（刀号 × 支架）。"""
        rows = await run(lambda: db.list_cuts(face, limit=limit, desc=True))
        rows.reverse()
        items = []
        for c in rows:
            pred = await run(db.get_prediction, face, c["cut_no"])
            items.append({
                "cut_no": c["cut_no"],
                "distance_m": c["distance_m"],
                "cut_time": c["cut_time"],
                "values": c["values"],
                "predicted": pred["values"] if pred else None,
            })
        return {"n_supports": cfg.face.n_supports, "items": items}

    @api.get("/alerts")
    async def alerts():
        return list(svc.alerts)

    # ---------- 审核 ----------
    @api.get("/review/cuts")
    async def review_list(status: str = "pending", limit: int = Query(200, ge=1, le=2000)):
        st = ["approved", "auto_approved"] if status == "approved" else status
        rows = await run(lambda: db.list_cuts(face, status=st, limit=limit, desc=True))
        return {"pending_count": await run(svc.pending_count), "items": [_cut_summary(c) for c in rows]}

    @api.get("/review/cuts/{cut_no}")
    async def review_detail(cut_no: int):
        c = await run(db.get_cut, face, cut_no)
        if c is None:
            raise HTTPException(404, "无此刀")
        prev = await run(db.prev_cuts, face, cut_no, 1)
        pred = await run(db.get_prediction, face, cut_no)
        return {**_cut_summary(c), "values": c["values"], "qc": c["qc"],
                "prev_values": prev[0]["values"] if prev else None,
                "predicted_values": pred["values"] if pred else None}

    async def _after_review():
        hub.publish("review_updated", await run(svc.pending_info))

    @api.post("/review/cuts/{cut_no}/approve")
    async def approve(cut_no: int, req: ApproveReq):
        # exclude_supports 不传（null）＝保留质检自动剔除的支架；传数组则整体替换
        try:
            c = await run(svc.review, cut_no, "approve", "大屏", req.exclude_supports, req.reason)
        except KeyError:
            raise HTTPException(404, "无此刀")
        except ValueError as e:
            raise HTTPException(422, str(e))
        await _after_review()
        return _cut_summary(c)

    @api.post("/review/cuts/{cut_no}/reject")
    async def reject(cut_no: int, req: RejectReq):
        try:
            c = await run(svc.review, cut_no, "reject", "大屏", None, req.reason)
        except KeyError:
            raise HTTPException(404, "无此刀")
        await _after_review()
        return _cut_summary(c)

    @api.post("/review/batch-approve")
    async def batch_approve(req: BatchApproveReq):
        nos = req.cut_nos
        if req.all_pending:
            nos = [c["cut_no"] for c in await run(lambda: db.list_cuts(face, status="pending", limit=10 ** 6))]
        done = 0
        for n in nos:
            with contextlib.suppress(KeyError):
                await run(svc.review, n, "approve", "大屏", None, "批量确认")
                done += 1
        await _after_review()
        return {"approved": done}

    @api.post("/review/batch-reject")
    async def batch_reject(req: BatchRejectReq):
        nos = req.cut_nos
        if req.all_pending:
            nos = [c["cut_no"] for c in await run(lambda: db.list_cuts(face, status="pending", limit=10 ** 6))]
        reason = (req.reason or "").strip() or "批量作废"
        done = 0
        for n in nos:
            with contextlib.suppress(KeyError):
                await run(svc.review, n, "reject", "大屏", None, reason)
                done += 1
        await _after_review()
        return {"rejected": done}
    # ---------- 设置 / 模型 / 训练 ----------
    @api.get("/settings")
    async def get_settings():
        return await run(svc.settings)

    @api.put("/settings")
    async def put_settings(req: SettingsReq):
        new = {k: v for k, v in req.model_dump().items() if v is not None}
        merged = {**await run(svc.settings), **new}
        if merged["warn_mpa"] >= merged["danger_mpa"]:
            raise HTTPException(422, "预警阈值需小于危险阈值")
        try:
            merged = await run(svc.put_settings, new)
        except ValueError as e:
            raise HTTPException(422, str(e))
        hub.publish("settings_updated", merged)
        return merged

    @api.get("/models")
    async def list_models():
        active = svc.model_info()
        return {"active": active["version"] if active else None, "items": await run(db.list_versions, face)}

    @api.post("/models/{version}/activate")
    async def activate(version: str):
        # 清理策略只删权重、保留 meta.json，所以这里要校验模型文件是否齐全
        if not bundle.available(cfg.models_dir, version):
            raise HTTPException(404, f"版本 {version} 的模型文件已清理，不能上线")
        if not await run(db.activate_version, face, version):
            raise HTTPException(404, "版本不存在或不可上线")
        await run(svc.reload_model)
        hub.publish("model_updated", svc.model_info())
        publish(await run(svc.refresh_prediction))
        return svc.model_info()

    @api.get("/train/requests")
    async def train_requests():
        return await run(db.list_train_requests)

    @api.post("/train")
    async def train(req: TrainReq):
        rid = await run(db.add_train_request, req.mode, "大屏")
        hub.publish("train_progress", {"stage": "queued", "mode": req.mode, "message": "训练请求已提交，等待训练器处理"})
        return {"id": rid, "status": "queued"}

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
        await ws.accept()
        q = hub.add(ws)
        try:
            snap = await run(svc.status)
            latest = await run(db.recent_cuts, face, 1)
            snap.update({"reading": ({**_cut_summary(latest[0]), "values": latest[0]["values"]} if latest else None),
                         "prediction": svc.latest_prediction, "alerts": list(svc.alerts)[:20]})
            await ws.send_text(message("snapshot", snap))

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
                    await ws.send_text(get.result())
            finally:
                reader.cancel()
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.remove(ws)

    # ---------- 大屏 ----------
    # 前端工程在 web/（Vite + Vue3 + Element Plus），构建产物为 web/dist；
    # 未构建时回退到改造前的静态页 web/legacy（自带 vendor/echarts），避免服务启动后白屏。
    web = cfg.base_dir / "web"
    dist = web / "dist"
    legacy = web / "legacy"
    if (dist / "index.html").exists():
        # 最后挂载，避免覆盖 /api 与 /ws
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    elif (legacy / "index.html").exists():
        log.warning("未找到 web/dist，暂时回退到旧版静态大屏；请先执行：cd web && npm install && npm run build")
        app.mount("/", StaticFiles(directory=legacy, html=True), name="web")
    return app
