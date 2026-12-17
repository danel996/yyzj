"""FastAPI 应用：HTTP API（/api/v1）、WebSocket（/ws/realtime）、托管大屏 web/。"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import os
import re
import shutil
import time
import uuid
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlparse

from fastapi import (APIRouter, Depends, FastAPI, File, HTTPException, Query, Request,
                     UploadFile, WebSocket, WebSocketDisconnect)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.gzip import GZipMiddleware

from yyzj.config import (Config, FACE_REVIEW_KEYS, FACE_SECTIONS, GLOBAL_SECTIONS,
                         FaceProfile, REMOVED_GLOBAL_KEYS, SourceCfg,
                         default_global_sections, load_config, portable_path)
from yyzj.config_store import ConfigStore, RevisionConflict
from yyzj.core import bundle, exporter as export_service
from yyzj.core.algorithms import ALGORITHMS, DEFAULT_MAIN, enabled_algorithms, primary_algorithm
from yyzj import integrity, license
from yyzj.maintenance import next_maintenance_start
from yyzj.server import cut_correction, heatmap, opc_import, profiles as profile_service
from yyzj.server.faces import FaceRegistry
from yyzj.server.hub import Hub, message
from yyzj.server.jobs import JobManager
from yyzj.server.opc_tasks import OpcTasks
from yyzj.server.processes import ProcessSupervisor
from yyzj.storage.db import to_json_values

BOOT_ID = uuid.uuid4().hex[:12]
RESTART_EXIT_CODE = 75
# 历史导入时只改起始刀号/距离：工作面还没有候选刀，可以重启该面的 OPC 任务热应用，
# 不需要整机重启 serve。
HOT_HISTORY_FIELDS = {"recognizer.start_cut", "recognizer.base_distance_m"}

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


class CutCorrectionReq(BaseModel):
    anchors: list[dict]
    token: str


class PredictReq(BaseModel):
    """对外固定预测下一刀（horizon=1）；多步递推仅作内部研究能力（见 README 2.3）。
    唯一例外是 3D 预测面板：/surface 的 forecast 提供连续多刀递推（10/20/30 刀选项）。"""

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
    train_every_n_cuts: int | None = Field(None, ge=1, le=1000)
    promote_tolerance: float | None = Field(None, ge=0, le=1)
    baseline_margin: float | None = Field(None, ge=-1, le=1)
    warn_mpa: float | None = Field(None, gt=0, lt=100)
    danger_mpa: float | None = Field(None, gt=0, lt=100)
    # 面板勾选的算法集合（全局共享）；至少 1 个，且必须是已注册算法
    algorithms: list[str] | None = None


class TrainReq(BaseModel):
    mode: Literal["finetune", "full"] = "finetune"
    # 缺省取工作面/全局启用的第一个算法
    algorithm: str | None = None


class RecognizerTrainReq(BaseModel):
    force: bool = False


class SourceReq(BaseModel):
    type: str = "opcua"
    url: str
    namespace_index: int = 2
    timeout_seconds: float = 15.0
    node_id_mode: str = "string"
    node_id_template: str = "ns={namespace};s=shields/{index}/sensor/{point_id}"
    index_start: int = 1
    index_end: int = 172
    index_step: int = 1
    points: list[str] = Field(default_factory=lambda: ["左前立柱压力", "右前立柱压力"])
    point_ids: dict[str, str] = Field(default_factory=dict)
    refresh_seconds: float = Field(60.0, ge=0.2, le=3600)
    # 原始分钟证据（opc_minutes）保留天数
    minutes_keep_days: int = Field(90, ge=1, le=3650)
    time_step_seconds: float = 0.0
    # 仅 mock 演示面：演示出刀间隔 / 业务刀间隔覆盖（秒）
    demo_cut_seconds: float = 0.0
    demo_interval_seconds: float = 0.0
    tag: str = "opcua"
    enabled: bool = True
    security_policy: str = "None"
    username: str = ""
    password: str = ""
    configured: bool = True


class RecognizerReq(BaseModel):
    # 识别器 ID（recognizers/ 下的目录名）；缺省：新建用默认识别器，更新沿用原值
    id: str | None = None
    state: str
    decision_minutes: int = 5
    start_cut: int = 1
    base_distance_m: float = 0.0
    maintenance_start_hour: int = 0
    maintenance_end_hour: int = 0
    pressure_min: float = 0.0
    pressure_max: float = 85.0
    fill_value: float = 30.0
    threshold: float | None = None
    min_gap_bins: int | None = None
    valid_ratio_min: float | None = None


_JOB_ARTIFACT = re.compile(r"^(\d+)(?:-[^./]+)?(?:\.(?:log|json))?$")


def _remove_job_artifacts(log_dir: Path, job_id: int) -> None:
    """删除某个任务的全部产物：<id>.log、<id>-<算法>.log/json 与 <id>/ 目录。"""
    log_dir = Path(log_dir)
    if not log_dir.is_dir():
        return
    for entry in log_dir.iterdir():
        m = _JOB_ARTIFACT.match(entry.name)
        if not m or int(m.group(1)) != int(job_id):
            continue
        with contextlib.suppress(OSError):
            if entry.is_dir():
                shutil.rmtree(entry)
            else:
                entry.unlink()


def _reset_recognizer_state(path) -> str | None:
    """更换识别器时把旧识别 state 改名备份（不删除），返回备份路径；没有 state 返回 None。"""
    path = Path(path)
    if not path.is_file():
        return None
    backup = path.with_name(f"{path.stem}.{datetime.now():%Y%m%d%H%M%S}.bak")
    path.replace(backup)
    return str(backup)


class ProfileReq(BaseModel):
    # 新建时可省略；服务端生成 face-0001 形式的唯一 id。
    id: str | None = None
    name: str = ""
    n_supports: int
    step_m: float = 1.0
    support_spacing_m: float | None = None
    face_length_m: float | None = None
    history_xlsx: str = ""
    history_meta: dict | None = None
    algorithms: list[str] = Field(default_factory=list)
    source: SourceReq
    recognizer: RecognizerReq
    revision: int | None = None


class RestartReq(BaseModel):
    confirm: bool = False
    reason: str | None = None


class BootstrapReq(BaseModel):
    algorithms: list[str] | None = None
    force: bool = False
    # None=沿用工作面/全局 [train].parallel_training；True/False=本次任务覆盖
    parallel: bool | None = None


class ResetReq(BaseModel):
    confirm: str
    delete_logs: bool = False


class GlobalConfigReq(BaseModel):
    data: dict
    revision: int | None = None


class FaceConfigReq(BaseModel):
    data: dict
    revision: int | None = None


class AnchorReq(BaseModel):
    """操作员刀号标定：anchor_cut = 现场已推进到 K（现场实际推进到的刀号），必须大于系统里已有的末刀。

    只影响下一刀：历史刀号不动，跳过的刀记为缺口。operator/note 可空，界面不再填写。
    """
    anchor_cut: int
    operator: str | None = None
    note: str | None = None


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


def create_app(cfg: Config, source=None, background: bool = True,
               no_ingest: bool = False, store: ConfigStore | None = None) -> FastAPI:
    integrity.check_license_module()
    # 序列号闸门下沉到服务层：绕过 run.py 直接起 ASGI 也必须过授权。
    # 固定按默认位置解析授权文件（config/license.lic），不引入额外参数。
    license.check_license([], None)
    store = store or getattr(cfg, "store", None) or ConfigStore(cfg.config_db)
    hub = Hub()
    registry = FaceRegistry(cfg, source_override=source, no_ingest=no_ingest)
    default_rt = registry.default_or_none()

    def publish(msgs, origin="", face_id=None):
        fid = face_id or registry.default_face
        for t, d in msgs:
            hub.publish(fid, t, d)
        if msgs:
            log.debug("推送 %d 条消息（face=%s%s）：%s", len(msgs), fid,
                      f"，来自 {origin}" if origin else "", "、".join(t for t, _ in msgs))

    async def run(fn, *a, **kw):
        return await asyncio.to_thread(fn, *a, **kw)

    opc_tasks = OpcTasks(registry, hub, publish, run)
    supervisor = ProcessSupervisor(store, cfg.base_dir, cfg.var_dir / "logs" / "jobs", BOOT_ID)
    supervisor.allow_start = background
    jobs = JobManager(store, supervisor, cfg.var_dir / "logs" / "jobs", BOOT_ID)
    app_state: dict = {}

    async def loop(fn, seconds, face_id):
        name = getattr(fn, "__name__", str(fn))
        while True:
            # 工作面被删除/重置后，启动时创建的轮询任务必须自行退出，
            # 否则会继续访问已删除的业务库并刷错误日志。
            if face_id not in registry.face_ids:
                return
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
            from yyzj.ingest.recognizer import registry as recognition_registry
            rec_info = recognition_registry.describe(rt.cfg, rt.db)
            log.info("face=%s 识别器：%s；识别模型：%s（%s）", rt.face_id,
                     rec_info["recognizer"], rec_info["path"] or "无", rec_info["source"])
            if rec_info.get("warning"):
                log.warning("face=%s %s", rt.face_id, rec_info["warning"])
            if rt.svc.model is not None and rt.svc.latest_prediction is None:
                try:
                    await run(rt.svc.refresh_prediction)
                except Exception:
                    log.exception("face=%s 启动时首次预测失败，等下一刀到来后重试", rt.face_id)
        store.mark_stale_jobs(BOOT_ID)
        for proc in store.list_processes():
            if proc.get("status") in ("running", "starting"):
                store.upsert_process(proc["kind"], proc["face_id"], pid=None,
                                     status="stopped", message="serve 重启",
                                     log_path=proc.get("log_path"),
                                     started_at=proc.get("started_at"))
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
                if registry.face_ids:
                    if cfg.app.opc_mode == "all":
                        await opc_tasks.start_all(registry.face_ids)
                    else:
                        await opc_tasks.start(registry.default_face)
                    log.info("OPC 连接模式：%s，当前连接 %s", cfg.app.opc_mode,
                             "、".join(opc_tasks.active_ids()) or "无")
                if cfg.train.auto_start_trainer:
                    try:
                        supervisor.ensure_trainer()
                    except Exception:
                        log.exception("训练器启动失败；请在界面手动启动")
        yield
        await opc_tasks.stop_all()
        for t in tasks:
            t.cancel()
        supervisor.stop_all()
        registry.close()

    app = FastAPI(title="工作面矿压预测服务", version="1.0", lifespan=lifespan)
    app.state.svc = default_rt.svc if default_rt is not None else None
    app.state.hub, app.state.registry = hub, registry
    app.state.store = store
    app.state.opc_tasks = opc_tasks
    app.state.supervisor = supervisor
    app.state.jobs = jobs
    app.state.boot_digest = store.global_digest()
    app.state.restart_requested = False
    app.state.restart_task = None
    app.state.boot_id = BOOT_ID
    app.state.uvicorn_server = None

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

    @app.middleware("http")
    async def _static_cache(request, call_next):
        """前端构建产物缓存策略：带 hash 的资源长缓存，入口 HTML 每次校验。

        之前静态文件没有 Cache-Control，浏览器会按启发式规则缓存 index.html，
        重新构建后仍引用旧 hash 资源，表现为必须手工硬刷新。
        """
        response = await call_next(request)
        path = request.url.path
        if not path.startswith(("/api/", "/ws/")):
            if path.startswith("/assets/"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            elif response.headers.get("content-type", "").startswith("text/html"):
                response.headers["Cache-Control"] = "no-cache"
        return response

    if cfg.server.allowed_origins:
        app.add_middleware(CORSMiddleware, allow_origins=cfg.server.allowed_origins, allow_methods=["*"],
                           allow_headers=["*"])
    # 最外层压缩静态资源与 API 响应；min_size 避免压缩过小的 JSON / 探针响应。
    app.add_middleware(GZipMiddleware, minimum_size=1024)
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
        supervisor.status()
        return await run(profile_service.list_faces, cfg, store, registry, opc_tasks)

    @api.get("/healthz")
    async def healthz():
        loaded = app.state.svc is not None and app.state.svc.model is not None
        data_dir = cfg.workspaces_dir
        writable = False
        free_gb = None
        with contextlib.suppress(OSError):
            data_dir.mkdir(parents=True, exist_ok=True)
            writable = os.access(data_dir, os.W_OK)
            free_gb = round(shutil.disk_usage(data_dir).free / 1024 ** 3, 1)
        return {"ok": True, "model_loaded": loaded,
                "faces": registry.face_ids, "boot_id": app.state.boot_id,
                "restart_required": store.global_digest() != app.state.boot_digest,
                "pid": os.getpid(), "data_dir": "var/faces",
                "data_writable": writable, "data_free_gb": free_gb}

    def _client(request: Request) -> str:
        return request.client.host if request.client else "-"

    def _conflict(exc: RevisionConflict) -> HTTPException:
        return HTTPException(409, detail={"message": str(exc),
                                          "current_revision": exc.current})

    @api.get("/status")
    async def status(rt=Depends(rt_dep)):
        return await run(rt.svc.status)

    @api.get("/opc/status")
    async def opc_status(rt=Depends(rt_dep)):
        """OPC UA 连接概况：地址、设备/测点数量、最近采集、检修与时钟。"""
        return rt.opc_status()

    @api.post("/opc/test")
    async def opc_test(req: SourceReq):
        """测试 OPC 地址/NodeId 映射：抽查首/中/尾支架，不保存配置。"""
        try:
            source = SourceCfg(**req.model_dump())
            from yyzj.ingest.opcua.probe import probe
            return await probe(source)
        except Exception as exc:
            return {"ok": False, "connected": False, "error": str(exc),
                    "warnings": [], "samples": [], "namespaces": []}

    @api.post("/opc/demo/start")
    async def opc_demo_start(face_id: str = Depends(face_dep)):
        """演示面进入大屏时给 mock 发开始指令：从面的下一刀开始、按演示出刀间隔回放。

        mock 与系统相互独立：这里只写 mock 的 demo/start_cut、demo/hold_seconds 两个节点。
        mock 已在回放/已放完时会忽略指令（幂等，重复进入大屏无副作用）；
        连不上 mock 时返回 502，不自动补发，由操作员启动 mock 后重新进入大屏。
        """
        from yyzj.ingest import demo_pace
        from yyzj.ingest.opcua.client import send_demo_start

        rt = registry.get(face_id)
        source = rt.cfg.source
        if not demo_pace.is_demo(source):
            raise HTTPException(409, "该工作面不是演示面（需要 mock 数据源并设置演示出刀间隔）")
        numbering = await run(rt.db.get_numbering, face_id)
        max_cut = int(await run(rt.db.max_cut, face_id))
        if max_cut <= 0:
            raise HTTPException(409, "还没有导入历史数据，无法确定从哪一刀开始")
        # 编号状态只在导入/标定时写，正常出刀期间落后于库内末刀；取两者较大值，
        # 否则重启 mock 后会从导入时的起点重放，与库里已有刀撞号。
        anchored = numbering.get("next_cut_no")
        next_cut = max(max_cut + 1, int(anchored)) if anchored is not None else max_cut + 1
        hold = demo_pace.demo_cut_seconds(source)
        try:
            state = await send_demo_start(source, int(next_cut), hold)
        except ConnectionError as exc:
            raise HTTPException(502, f"mock 未连接，请先启动对应的 mock 程序（40109 或 40086）：{exc}") from exc
        return {"face": face_id, "start_cut": int(next_cut), "hold_seconds": hold,
                "mock_state": state,
                "mock_state_label": demo_pace.STATE_LABELS.get(state or "", state)}

    @api.post("/opc/demo/reset")
    async def opc_demo_reset(request: Request, face_id: str = Depends(face_dep),
                             confirm: str = Query(..., description="确认工作面 id")):
        """把演示面回滚到“只剩历史刀”并让 mock 回到 waiting；不重建工作面、不重训模型。

        顺序：停该面 OPC → 复位 mock → 备份 → 回滚业务库 → 重启 OPC（原本在跑才重启）。
        mock 复位失败时面数据保持不动；回滚失败时 mock 已 waiting，可安全重试。
        """
        from yyzj.ingest import demo_pace
        from yyzj.ingest.opcua.client import send_demo_reset

        rt = registry.get(face_id)
        source = rt.cfg.source
        if not demo_pace.is_demo(source):
            raise HTTPException(409, "该工作面不是演示面（需要 mock 数据源并设置演示出刀间隔）")
        if confirm != face_id:
            raise HTTPException(422, "confirm 必须等于工作面 id")
        active = store.active_job(face_id)
        if active is not None:
            raise HTTPException(409, detail={"message": "请先取消或等待训练任务",
                                             "job_id": active["id"]})

        baseline = await run(rt.db.history_baseline, face_id)
        if baseline is None:
            raise HTTPException(409, "还没有导入历史数据，无法回滚演示")
        history_max = int(baseline["cut_no"])
        start_cut = history_max + 1
        next_distance = round(float(baseline["distance_m"]) + float(rt.cfg.face.step_m), 4)

        # 保留模型 = 模型必须已经训练到历史末刀，且没见过即将删除的演示刀。
        ready = await run(profile_service._prediction_ready, rt.cfg, rt.db)
        missing = [alg for alg, ok in ready.items() if not ok]
        if missing:
            raise HTTPException(409, f"模型未就绪（{'、'.join(missing)}），不能保留模型重新演示")
        for alg in enabled_algorithms(rt.cfg):
            version = await run(rt.db.active_version, face_id, alg)
            if version is None or rt.svc.models.get(alg) is None:
                raise HTTPException(409, f"{alg} 的模型未加载，不能重新演示")
            train_to = version.get("train_to_cut")
            if (bool(version.get("includes_sim")) or train_to is None
                    or int(train_to) > history_max):
                raise HTTPException(
                    409, f"{alg} 模型训练到第 {train_to} 刀"
                         f"（含演示数据={bool(version.get('includes_sim'))}），"
                         "不能保留；请先恢复历史模型或重新训练")
        rec = rt.cfg.recognizer
        if rec is not None and int(getattr(rec, "start_cut", 1) or 1) > start_cut:
            raise HTTPException(409, f"识别器起始刀 {rec.start_cut} 晚于历史末刀，无法回滚")

        was_running = opc_tasks.is_running(face_id)
        if was_running:
            await opc_tasks.stop(face_id)
            if rt.opc_snapshot().get("task_running"):
                raise HTTPException(409, "OPC 采集任务未能停止，请稍后重试")

        try:
            mock = await send_demo_reset(source)
        except ConnectionError as exc:
            if was_running:
                await opc_tasks.start(face_id)
            raise HTTPException(
                502, f"mock 未连接或版本不支持重新演示，请关闭 mock 窗口并用新版启动：{exc}") from exc
        if mock.get("state") != "waiting" or mock.get("cut_index") not in (None, 0):
            if was_running:
                await opc_tasks.start(face_id)
            raise HTTPException(
                502, f"mock 未回到等待状态（state={mock.get('state')}，"
                     f"cut_index={mock.get('cut_index')}），请重启 mock 后重试")

        db_backup = rt.cfg.var_dir / f"yyzj.db.demo-{datetime.now():%Y%m%d%H%M%S}"
        try:
            await run(rt.db.backup, db_backup)
        except Exception as exc:
            if was_running:
                await opc_tasks.start(face_id)
            raise HTTPException(500, f"回滚前备份失败：{exc}") from exc

        try:
            deleted = await run(rt.db.rewind_demo, face_id,
                                start_cut=start_cut, next_distance_m=next_distance)
        except Exception as exc:
            if was_running:
                await opc_tasks.start(face_id)
            log.exception("face=%s 回滚演示数据失败", face_id)
            raise HTTPException(500, f"回滚演示数据失败：{exc}") from exc

        state_backup = None
        if rec is not None:
            try:
                state_backup = _reset_recognizer_state(rt.cfg.path(rec.state))
            except OSError:
                log.exception("face=%s 回滚后备份识别 state 失败", face_id)

        # 清掉运行时缓存，重建第 M+1 刀的预测；大屏通过 WebSocket 立即收到新预测。
        rt.svc.latest_prediction = None
        rt.svc._forecast_cache.clear()
        rt.svc._regress_run = 0
        rt.svc._backlog_on = False
        rt.svc._pending_msgs.clear()
        try:
            rt.svc.alerts.clear()
            rt.svc.alerts.extend(await run(rt.db.recent_alerts, 50))
        except Exception:
            log.exception("face=%s 回滚后重载告警失败", face_id)
        rt.opc_update(live=None, demo=None)
        try:
            publish(await run(rt.svc.refresh_prediction), origin="demo-reset",
                    face_id=face_id)
        except Exception:
            log.exception("face=%s 回滚后重建预测失败", face_id)

        opc_result = {"restarted": False, "connected": None,
                      "startup_ok": None, "error": None}
        if was_running:
            event = getattr(rt, "startup_event", None)
            await opc_tasks.start(face_id)
            if event is not None:
                try:
                    await asyncio.wait_for(event.wait(), timeout=30.0)
                except asyncio.TimeoutError:
                    opc_result["error"] = "识别内核初始化超时"
            snap = rt.opc_snapshot()
            opc_result.update({
                "restarted": True,
                "connected": bool(snap.get("connected")),
                "startup_ok": snap.get("startup_ok"),
                "error": opc_result["error"] or snap.get("startup_error") or snap.get("last_error"),
            })

        store.audit("face.demo.reset", face_id, {
            "history_max_cut": history_max, "start_cut": start_cut,
            "deleted": deleted, "db_backup": str(db_backup),
            "state_backup": state_backup, "mock_state": mock.get("state"),
            "opc": opc_result,
        }, _client(request))
        return {
            "face": face_id, "history_max_cut": history_max,
            "start_cut": start_cut, "next_distance_m": next_distance,
            "deleted": deleted,
            "mock_state": mock.get("state"),
            "mock_state_label": demo_pace.STATE_LABELS.get(
                mock.get("state") or "", mock.get("state")),
            "backup": str(db_backup), "state_backup": state_backup,
            "opc": opc_result,
        }

    # ---------- 工作面配置 ----------
    def _profile_error(exc: profile_service.ProfileError) -> HTTPException:
        return HTTPException(getattr(exc, "status", 422), detail={
            "message": str(exc),
            "errors": getattr(exc, "errors", []),
            "warnings": getattr(exc, "warnings", []),
        })

    def _validation_error(res: dict) -> HTTPException:
        return HTTPException(422, detail={
            "message": "配置校验失败",
            "errors": res.get("errors") or [],
            "warnings": res.get("warnings") or [],
        })

    def _should_run_opc(face_id: str) -> bool:
        if not background or no_ingest:
            return False
        return cfg.app.opc_mode == "all" or face_id == registry.default_face

    def _runtime_profile(rt) -> FaceProfile | None:
        if rt is None:
            return None
        return FaceProfile(
            face=copy.deepcopy(rt.cfg.face), source=copy.deepcopy(rt.cfg.source),
            recognizer=copy.deepcopy(rt.cfg.recognizer),
            algorithms=enabled_algorithms(rt.cfg), revision=rt.revision,
        )

    @api.get("/faces/{face_id}")
    async def get_face(face_id: str):
        try:
            return await run(profile_service.detail, cfg, store, registry, opc_tasks, face_id)
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None

    @api.get("/faces/{face_id}/config")
    async def get_face_config(face_id: str):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        sections = await run(store.list_face_config, face_id)
        out = {}
        for section in sections:
            item = await run(store.get_face_config, face_id, section)
            if item is not None:
                out[section] = item
        effective: dict[str, dict] = {}
        try:
            fresh = await run(load_config, store=store)
            face_cfg = fresh.for_face(face_id) if face_id in fresh.face_ids else None
            if face_cfg is not None:
                for section in FACE_SECTIONS:
                    effective[section] = asdict(getattr(face_cfg, section))
        except Exception:
            effective = {}
        return {"face_id": face_id, "sections": out, "effective": effective}

    @api.put("/faces/{face_id}/config/{section}")
    async def update_face_config(face_id: str, section: str, req: FaceConfigReq, request: Request):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if section not in FACE_SECTIONS:
            raise HTTPException(422, f"不支持的配置段：{section}")
        if section == "review":
            bad = sorted(set(req.data) - FACE_REVIEW_KEYS)
            if bad:
                raise HTTPException(422, f"审核参数不允许按面覆盖：{', '.join(bad)}")
        try:
            saved = await run(store.update_face_config, face_id, section, req.data, req.revision)
        except RevisionConflict as exc:
            raise _conflict(exc) from None
        store.audit("face.config", face_id, {"section": section}, _client(request))
        return {"saved": True, "face_id": face_id, "section": section, **saved,
                "restart_required": ["profile"]}

    @api.get("/faces/{face_id}/onboarding")
    async def face_onboarding(face_id: str):
        try:
            detail = await run(profile_service.detail, cfg, store, registry, opc_tasks, face_id)
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None
        rows = await run(profile_service.list_faces, cfg, store, registry, opc_tasks)
        training = next((row.get("training") for row in rows if row.get("id") == face_id), None)
        return {
            "id": face_id,
            "onboarding": detail.get("onboarding"),
            "onboarding_reason": detail.get("onboarding_reason"),
            "ready": detail.get("ready"),
            "missing_algorithms": detail.get("missing_algorithms"),
            "training": training,
        }

    @api.post("/faces/{face_id}/onboarding/retry")
    async def retry_onboarding(face_id: str):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载到当前 serve，请先重启 serve")
        rt = registry.get(face_id)
        ready = await run(profile_service._prediction_ready, rt.cfg, rt.db)
        algorithms = [alg for alg, ok in ready.items() if not ok] or enabled_algorithms(rt.cfg)
        job = await run(jobs.submit, "bootstrap", face_id, force=True,
                        params={"algorithms": algorithms})
        return {"job": job, "algorithms": algorithms}

    @api.post("/faces/validate")
    async def validate_face(req: ProfileReq):
        payload = req.model_dump()
        face_id = req.id if store.get_face(req.id) is not None else None
        return await run(profile_service.validate_payload, cfg, payload, face_id, registry, store)

    @api.post("/faces/validate-history")
    async def validate_history(request: Request, filename: str = Query(..., min_length=1),
                               face_id: str | None = Query(None)):
        """上传历史表并返回体检结果，不落库。"""
        body = await request.body()
        target = face_id if face_id and store.get_face(face_id) is not None else "new"
        try:
            return await run(profile_service.parse_xlsx, cfg, body, filename, target)
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None

    @api.post("/faces")
    async def create_face(req: ProfileReq, request: Request):
        payload = req.model_dump()
        if not payload.get("id"):
            payload["id"] = await run(store.next_face_id)
        rec = dict(payload.get("recognizer") or {})
        if not rec.get("id"):
            from yyzj.ingest.recognizer import plugins as _plugins
            rec["id"] = _plugins.DEFAULT_ID
        state = str(rec.get("state") or "")
        if not state or "pending" in state:
            # 存相对路径：整目录拷贝部署后仍然有效（绝对路径会指向旧位置，识别状态丢失）
            rec["state"] = portable_path(cfg.workspaces_dir / payload["id"] / "recognizer_state.json",
                                         cfg.base_dir)
        payload["recognizer"] = rec
        res = await run(profile_service.validate_payload, cfg, payload, None, registry, store)
        if not res["ok"]:
            raise _validation_error(res)
        try:
            row = await run(store.create_face, payload)
        except Exception as exc:
            raise HTTPException(422, detail={"message": str(exc), "errors": [],
                                             "warnings": res["warnings"]}) from exc
        store.audit("face.create", payload["id"], {"revision": row["revision"]}, _client(request))
        return {
            "saved": True, "id": payload["id"], "file": None, "backup": None,
            "revision": row["revision"],
            "applied": {"opc_restarted": False, "connected": None, "fields": [],
                        "error": None, "rolled_back": False},
            "restart_required": ["profile"], "warnings": res["warnings"],
        }

    @api.put("/faces/{face_id}")
    async def update_face(face_id: str, req: ProfileReq, request: Request):
        payload = req.model_dump()
        row = store.get_face(face_id)
        if row is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        # 识别器 ID 缺省时沿用原值，避免旧前端的请求把 40109 面悄悄改回默认识别器。
        rec_payload = dict(payload.get("recognizer") or {})
        if not rec_payload.get("id"):
            from yyzj.ingest.recognizer import plugins as _plugins
            rec_payload["id"] = ((row.get("recognizer") or {}).get("id")
                                 or _plugins.DEFAULT_ID)
            payload["recognizer"] = rec_payload
        # 密码不回显：前端留空表示沿用原密码，只有显式填写才覆盖。
        src = payload.get("source") or {}
        if not src.get("password") and row.get("source"):
            raw_source = row["source"]
            if isinstance(raw_source, str):
                try:
                    old_source = json.loads(raw_source)
                except (TypeError, ValueError):
                    old_source = {}
            else:
                old_source = dict(raw_source)
            if old_source.get("password"):
                src["password"] = old_source["password"]
        res = await run(profile_service.validate_payload, cfg, payload, face_id, registry, store)
        if not res["ok"]:
            raise _validation_error(res)

        # 创建闭环状态：历史入库（库里有刀）后进入 history_ready；
        # 训练任务会改为 training/ready/failed。history_xlsx 只是来源文件名，不参与判定。
        max_cut = 0
        if face_id in registry.face_ids:
            try:
                max_cut = int(await run(registry.get(face_id).db.max_cut, face_id))
            except Exception:
                max_cut = 0
        if (row.get("onboarding") or "draft") in ("draft", "configuring"):
            if max_cut > 0:
                payload["onboarding"] = "history_ready"
            elif (payload.get("source") or {}).get("configured"):
                payload["onboarding"] = "configuring"

        old_profile = _runtime_profile(registry.get(face_id) if face_id in registry.face_ids else None)
        if old_profile is None:
            old_profile = profile_service.profile_from_payload(row)
            old_profile.revision = int(row["revision"])
        new_profile = await run(profile_service.profile_from_payload, payload)
        new_profile.revision = int(row["revision"]) + 1
        new_profile.onboarding = str(payload.get("onboarding") or row.get("onboarding") or "draft")
        new_profile.onboarding_reason = str(row.get("onboarding_reason") or "")
        new_profile.history_meta = (payload.get("history_meta") if isinstance(payload.get("history_meta"), dict)
                                    else (row.get("history_meta") or {}))
        try:
            new_profile.overrides = store.list_face_config(face_id)
        except Exception:
            new_profile.overrides = {}
        rt = registry.get(face_id) if face_id in registry.face_ids else None

        impact = profile_service.diff_profiles(old_profile, new_profile)
        if impact["blocked"]:
            raise HTTPException(422, detail={
                "message": "存在不可修改字段", "errors": [
                    {"field": f, "message": "不可修改；请新建工作面或重置工作区"}
                    for f in impact["blocked"]
                ], "warnings": res["warnings"],
            })

        # 更换识别器：只允许在该面 OPC 任务停止时进行，改完后识别状态重置、刀号接着库里的锚点编。
        rec_changed = "recognizer.id" in impact["display"]
        if rec_changed and (opc_tasks.is_running(face_id)):
            raise HTTPException(409, detail={
                "message": "更换识别器前请先停止该工作面的 OPC 任务",
                "errors": [{"field": "recognizer.id",
                            "message": "OPC 任务运行中不能更换识别器；请先停止采集"}],
                "warnings": res["warnings"]})

        # 历史导入只改 start_cut/base_distance_m 时按热应用处理；已有候选刀的工作面
        # 即使没有 events 也保持重启要求，避免运行中的刀号/距离被悄悄改写。
        restart_fields = set(impact["restart_required"])
        if rt is not None and restart_fields and restart_fields <= HOT_HISTORY_FIELDS:
            try:
                no_cuts = await run(rt.db.max_cut, face_id) == 0
            except Exception:
                no_cuts = False
            if no_cuts:
                impact["hot"].extend(sorted(restart_fields))
                impact["restart_required"] = []

        try:
            saved_row = await run(store.update_face, face_id, payload, req.revision)
        except RevisionConflict as exc:
            raise _conflict(exc) from None

        if rec_changed:
            old_id = (old_profile.recognizer.id if old_profile.recognizer else None)
            moved = _reset_recognizer_state(cfg.path(new_profile.recognizer.state))
            if rt is not None:
                rt.recognizer = None
            store.audit("face.recognizer.change", face_id,
                        {"from": old_id, "to": new_profile.recognizer.id,
                         "state_backup": moved}, _client(request))

        # 历史导入前（库里没刀）改起始刀号/距离：state 里可能已有导入前的候选刀（从未入库），
        # 按新起点重排，否则运行中的识别器和下次启动都会因“已有候选刀”拒绝新起点。
        elif max_cut == 0 and new_profile.recognizer is not None and (
                set(impact["hot"]) | set(impact["restart_required"])) & HOT_HISTORY_FIELDS:
            new_rec = new_profile.recognizer
            live = getattr(rt, "recognizer", None) if rt is not None else None
            try:
                if live is not None and hasattr(live, "rebase"):
                    async with rt.ingest_lock:
                        await run(live.rebase, new_rec.start_cut, new_rec.base_distance_m)
                else:
                    from yyzj.ingest.recognizer.tracker import rebase_state_file
                    await run(rebase_state_file, cfg.path(new_rec.state),
                              new_rec.start_cut, new_rec.base_distance_m)
            except Exception:
                log.exception("face=%s 按新起点重排识别 state 失败", face_id)

        if rt is None:
            return {
                "saved": True, "file": f"{face_id}.toml", "backup": None,
                "revision": saved_row["revision"],
                "applied": {"opc_restarted": False, "connected": None, "fields": [],
                            "error": None, "rolled_back": False},
                "restart_required": ["profile"], "warnings": res["warnings"],
            }

        if rt is not None and (
            "recognizer.maintenance_start_hour" in impact["hot"]
            or "recognizer.maintenance_end_hour" in impact["hot"]
        ):
            with rt.opc_lock:
                rt.maintenance["mode"] = "auto"
                rt.maintenance["until"] = None
            rt.maintenance_event.set()

        if impact["restart_required"]:
            return {
                "saved": True, "file": f"{face_id}.toml", "backup": None,
                "revision": saved_row["revision"],
                "applied": {"opc_restarted": False, "connected": None, "fields": [],
                            "error": None, "rolled_back": False},
                "restart_required": impact["restart_required"],
                "warnings": res["warnings"],
            }

        applied_fields = impact["hot"] + impact["display"]
        registry.apply_profile(face_id, new_profile, saved_row["revision"])
        if not impact["hot"]:
            return {
                "saved": True, "file": f"{face_id}.toml", "backup": None,
                "revision": saved_row["revision"],
                "applied": {"opc_restarted": False, "connected": None,
                            "fields": applied_fields, "error": None, "rolled_back": False},
                "restart_required": [], "warnings": res["warnings"],
            }
        if not (opc_tasks.is_running(face_id) or _should_run_opc(face_id)):
            return {
                "saved": True, "file": f"{face_id}.toml", "backup": None,
                "revision": saved_row["revision"],
                "applied": {"opc_restarted": False, "connected": False,
                            "fields": applied_fields, "reason": "inactive",
                            "error": None, "rolled_back": False},
                "restart_required": [], "warnings": res["warnings"],
            }
        result = await opc_tasks.restart(face_id)
        if result.get("startup_ok") is not True:
            registry.apply_profile(face_id, old_profile, row["revision"])
            await opc_tasks.restart(face_id)
            raise HTTPException(409, detail={
                "message": f"热应用失败，已回滚运行时：{result.get('error') or '初始化失败'}",
                "saved": True, "rolled_back": True, "revision": saved_row["revision"],
                "errors": [{"field": "opc", "message": str(result.get("error") or "初始化失败")}],
            })
        return {
            "saved": True, "file": f"{face_id}.toml", "backup": None,
            "revision": saved_row["revision"],
            "applied": {"opc_restarted": True, "connected": bool(result.get("connected")),
                        "fields": applied_fields, "error": result.get("error"),
                        "rolled_back": False},
            "restart_required": [], "warnings": res["warnings"],
        }

    @api.delete("/faces/{face_id}")
    async def delete_face(face_id: str, request: Request, confirm: str = Query(...),
                          delete_data: bool = Query(False)):
        row = store.get_face(face_id)
        if row is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if confirm != face_id:
            raise HTTPException(422, "confirm 必须等于工作面 id")
        active = store.active_job(face_id)
        if active is not None:
            raise HTTPException(409, detail={"message": "该工作面还有排队/运行中的任务",
                                             "job_id": active["id"]})
        await opc_tasks.stop(face_id)
        if delete_data:
            target = cfg.workspaces_dir / face_id
            if target.exists():
                try:
                    await run(shutil.rmtree, target)
                except OSError as exc:
                    raise HTTPException(409, f"删除数据目录失败：{exc}") from exc
        # 任务记录与日志始终随工作面删除，避免留下指向不存在工作面的孤儿任务。
        for job in store.delete_jobs_for_face(face_id):
            log_path = Path(str(job.get("log_path") or ""))
            if log_path.is_file():
                with contextlib.suppress(OSError):
                    log_path.unlink()
            # <id>-<算法>.log 与 <id>/ 结果目录也一并清掉
            _remove_job_artifacts(cfg.var_dir / "logs" / "jobs", job["id"])
        registry.remove(face_id)
        store.delete_face(face_id)
        store.audit("face.delete", face_id, {"delete_data": delete_data}, _client(request))
        return {"deleted": True, "face": face_id, "delete_data": delete_data}

    @api.post("/faces/{face_id}/activate")
    async def activate_face(face_id: str):
        try:
            registry.resolve(face_id)
        except KeyError:
            raise HTTPException(404, f"未知工作面：{face_id}") from None
        mode = cfg.app.opc_mode
        active: list[str] = []
        if background and not no_ingest:
            if mode == "active":
                active = await opc_tasks.activate(face_id)
            else:
                await opc_tasks.start(face_id)
                active = opc_tasks.active_ids()
        registry.default_face = face_id
        cfg.app.default_face = face_id
        return {"face": face_id, "opc_mode": mode, "active": active}

    @api.post("/faces/{face_id}/opc/reconnect")
    async def reconnect_face_opc(face_id: str):
        """手动让该面 OPC 立即重连；保留自动重连。"""
        row = store.get_face(face_id)
        if row is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载，请先重启 serve")
        if not bool((row.get("source") or {}).get("configured", True)):
            raise HTTPException(409, "该工作面尚未完成 OPC 配置")
        if not opc_tasks.is_running(face_id) and not _should_run_opc(face_id):
            raise HTTPException(409, "当前 opc_mode=active 只连接默认工作面；请先切换工作面")
        result = await opc_tasks.reconnect(face_id)
        return {"face": face_id, **result}

    # ---------- 刀号标定 / 原始分钟证据 ----------
    async def _anchor_payload(rt) -> dict:
        max_cut = int(await run(rt.db.max_cut, rt.face_id))
        latest = await run(rt.db.recent_cuts, rt.face_id, 1)
        last = latest[0] if latest else None
        numbering = await run(rt.db.get_numbering, rt.face_id)
        live = getattr(rt, "recognizer", None)
        rec_state = await run(live.numbering_snapshot) if live is not None else None
        next_cut = int((rec_state or {}).get("next_cut_no")
                       or numbering.get("next_cut_no") or max_cut + 1)
        return {
            "face": rt.face_id,
            "last_cut": None if last is None else {
                "cut_no": int(last["cut_no"]), "cut_time": last["cut_time"]},
            "max_cut": max_cut,
            # 当前刀 K（标定过就是标定值）与预测刀 K+1
            "current_cut": max(next_cut - 1, max_cut),
            "next_cut_no": max(next_cut, max_cut + 1),
            # 标定值必须大于已有数据的最新一刀
            "min_anchor_cut": max_cut + 1,
            "applied_live": rec_state is not None,
        }

    async def _apply_anchor(rt, anchor: int, operator, note) -> dict:
        face, db = rt.face_id, rt.db
        step = float(rt.cfg.face.step_m)
        max_cut = int(await run(db.max_cut, face))
        if anchor <= max_cut:
            raise HTTPException(422, f"刀号必须大于系统里已有的第 {max_cut} 刀")
        latest = await run(db.recent_cuts, face, 1)
        last = latest[0] if latest else None
        last_dist = float(last["distance_m"] or 0.0) if last else None
        rec = rt.cfg.recognizer
        base = float(getattr(rec, "base_distance_m", 0.0)) if rec else 0.0
        start_cut = int(getattr(rec, "start_cut", 1)) if rec else 1

        # 第 M+1…N 刀都没入库，记为缺口（至少 1 刀）；新刀到来前重新标定时，
        # add_anchor_gap 会替换上一次标定写的缺口
        missed = int(anchor) - max_cut
        next_dist = (base + (anchor - start_cut + 2) * step) if last_dist is None             else last_dist + (missed + 1) * step
        if last is not None:
            await run(db.add_anchor_gap, face, last["cut_time"], max_cut, int(anchor), missed, note)

        next_cut = int(anchor) + 1
        next_dist = round(float(next_dist), 4)
        await run(db.set_numbering, face, next_cut_no=next_cut, next_distance_m=next_dist)
        await run(db.add_anchor, face, int(anchor), next_dist, mode="forward",
                  operator=operator, note=note)
        if getattr(rt, "recognizer", None) is not None:
            await run(rt.recognizer.set_anchor, next_cut, next_dist)
        rt.svc.latest_prediction = None
        prediction_msgs = await run(rt.svc.refresh_prediction)
        # 立即用新刀号重推一次 live：不等 OPC 周期，实测/预测面板标题马上变成新刀号。
        # values 沿用最近一次 live 的读数，只改刀号/距离（当前刀 K = anchor）。
        live_msgs: list = []
        last_live = rt.opc_snapshot().get("live")
        if isinstance(last_live, dict) and last_live.get("values"):
            fresh_live = {**last_live, "cut_no": int(anchor),
                          "distance_m": round(next_dist - step, 4)}
            rt.opc_update(live=fresh_live)
            live_msgs = [("live", fresh_live)]
        publish(prediction_msgs + live_msgs, origin="anchor", face_id=face)
        return {"face": face, "anchor_cut": int(anchor),
                "next_cut_no": next_cut, "next_distance_m": next_dist,
                "applied_live": getattr(rt, "recognizer", None) is not None}

    @api.get("/faces/{face_id}/anchor")
    async def get_face_anchor(face_id: str):
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载，请先重启 serve")
        return await _anchor_payload(registry.get(face_id))

    @api.post("/faces/{face_id}/anchor")
    async def set_face_anchor(face_id: str, req: AnchorReq):
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载，请先重启 serve")
        rt = registry.get(face_id)
        async with rt.numbering_lock:
            async with rt.ingest_lock:
                return await _apply_anchor(rt, int(req.anchor_cut), req.operator, req.note)

    @api.get("/opc/minutes")
    async def opc_minutes(start: str | None = None, end: str | None = None,
                          limit: int = Query(20000, ge=1, le=100000), rt=Depends(rt_dep)):
        """原始分钟证据（默认保留 90 天），供操作员核对漏检/误检。"""
        return {"face": rt.cfg.face.id,
                "items": await run(rt.db.list_minutes, rt.cfg.face.id, start, end, limit)}

    @api.get("/opc/minutes/template")
    async def opc_minutes_template(rt=Depends(rt_dep)):
        """下载分钟证据补录 xlsx 模板（按当前面支架数生成列）。"""
        face = rt.cfg.face.id
        data = await run(opc_import.build_template_xlsx, face, int(rt.cfg.face.n_supports))
        return Response(
            content=data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition":
                     f"attachment; filename=opc-backfill-{face}.xlsx"})

    @api.post("/opc/minutes")
    async def put_opc_minutes(file: UploadFile = File(...), rt=Depends(rt_dep)):
        """上传 xlsx 补录原始分钟证据，只写 opc_minutes：不进 cuts、不计刀、不重算预测。

        表格列：minute、左前 1..n、右前 1..n。相同 face+minute 会覆盖，便于修正补录数据。
        """
        face = rt.cfg.face.id
        raw = await file.read()
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(413, "xlsx 文件超过 20 MB")
        try:
            rows = opc_import.parse_backfill_xlsx(raw, int(rt.cfg.face.n_supports))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        written = await run(rt.db.upsert_minutes, face, rows)
        return {"face": face, "imported": written,
                "first": rows[0]["minute"], "last": rows[-1]["minute"]}

    @api.get("/opc/cut-correction/template")
    async def cut_correction_template(rt=Depends(rt_dep)):
        return Response(content=await run(cut_correction.template),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f"attachment; filename=cut-correction-{rt.face_id}.xlsx"})

    @api.get("/opc/cut-correction")
    async def get_cut_correction(rt=Depends(rt_dep)):
        saved = await run(rt.db.get_settings, {cut_correction.KEY: []})
        return {"anchors": saved[cut_correction.KEY]}

    @api.post("/opc/cut-correction/preview")
    async def preview_cut_correction(file: UploadFile = File(...), rt=Depends(rt_dep)):
        raw = await file.read(20 * 1024 * 1024 + 1)
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(413, "xlsx 文件超过 20 MB")
        try:
            anchors = await run(cut_correction.parse_xlsx, raw)
            step = float(rt.cfg.face.step_m)
            rec = rt.cfg.recognizer
            origin = float(rec.base_distance_m) + (1 - int(rec.start_cut)) * step
            return await run(cut_correction.preview, rt.db, rt.face_id, anchors, step, origin)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    @api.post("/opc/cut-correction/apply")
    async def apply_cut_correction(req: CutCorrectionReq, rt=Depends(rt_dep)):
        async with rt.numbering_lock:
            async with rt.ingest_lock:
                # 后台训练跨进程读写同一份数据；应用前必须停止训练器。
                if supervisor.trainer_running() or any(
                    store.list_jobs(status=s, limit=1) for s in ("running", "cancelling")
                ):
                    raise HTTPException(409, "请先停止训练器，校正完成后重新全量训练")
                def commit_locked():
                    with supervisor.data_change_lock:
                        if supervisor.trainer_running():
                            raise ValueError("训练器已启动，请停止后重新预览")
                        return commit()

                def commit():
                    from yyzj.ingest.recognizer.tracker import load_state, write_state
                    from yyzj.ingest.recognizer.registry import active_key, recognizer_id
                    step = float(rt.cfg.face.step_m)
                    origin = float(rt.cfg.recognizer.base_distance_m) + (1 - int(rt.cfg.recognizer.start_cut)) * step
                    result = cut_correction.preview(rt.db, rt.face_id, req.anchors, step, origin)
                    if result["token"] != req.token or not result["can_apply"]:
                        raise ValueError("预览已过期或存在冲突，请重新上传预览")
                    backup = rt.db.path.parent / "backups" / f"cut-correction-{uuid.uuid4().hex}.db"
                    rt.db.backup(backup)
                    state_path = rt.cfg.path(rt.cfg.recognizer.state)
                    original = load_state(state_path)
                    state_backup = None
                    if original is not None:
                        state_backup = backup.with_suffix(".state.json")
                        shutil.copy2(state_path, state_backup)
                        fresh = copy.deepcopy(original)
                        fresh.update(events=[], pending=None, last_event=None,
                                     next_cut_no=result["next_cut_no"], next_distance_m=result["next_distance_m"])
                        write_state(state_path, fresh)
                    try:
                        result = cut_correction.apply(rt.db, rt.face_id, req.anchors, step, req.token, origin)
                    except Exception:
                        if original is not None:
                            write_state(state_path, original)
                        raise
                    rec = getattr(rt, "recognizer", None)
                    if rec is not None:
                        rec.st.update(events=[], pending=None, last_event=None,
                                      next_cut_no=result["next_cut_no"], next_distance_m=result["next_distance_m"])
                        rec._delivered = 0
                    rt.svc.latest_prediction = None
                    # 只清当前面所用识别器的激活 key，避免全局清理波及其它工作面。
                    rt.db.delete_setting(active_key(recognizer_id(rt.cfg)))
                    # 编号来源已变，即使没有逐刀改号，旧模型与旧预测也不能继续用。
                    rt.svc.reload_model(force=True)
                    rt.recognizer_reload.set()
                    rt.opc_update(live=None)
                    result["backup"] = str(backup)
                    result["state_backup"] = str(state_backup) if state_backup else None
                    return result
                try:
                    result = await run(commit_locked)
                except ValueError as exc:
                    raise HTTPException(409, str(exc)) from None
        store.audit("face.cut_correction", rt.face_id,
                    {"changed": result["changed"], "anchors": result["anchors"],
                     "backup": result["backup"], "state_backup": result.get("state_backup")})
        publish([("live", None), ("alert", rt.svc._push_alert(
            1, "system", "历史刀数已校正，请刷新页面并重新全量训练模型"))],
                origin="cut_correction", face_id=rt.face_id)
        return result

    @api.get("/opc/fingerprint")
    async def opc_fingerprint(hours: int = Query(6, ge=1, le=168),
                              rt=Depends(rt_dep)):
        """原始分钟证据的冻结体检：只回指纹，不回 221 路数组。

        frozen=true 表示窗口内行数足够但快照完全相同——采集在写、数据源没动。
        """
        latest = await run(rt.db.latest_minute, rt.cfg.face.id)
        if not latest:
            return {"face": rt.cfg.face.id, "rows": 0, "distinct": 0,
                    "first": None, "last": None, "unchanged_minutes": 0, "frozen": False}
        t_end = heatmap.parse_time(latest)
        if t_end is None:
            raise HTTPException(422, f"最近分钟时间格式无法识别：{latest}")
        t_start = t_end - timedelta(hours=int(hours))
        fp = await run(rt.db.minute_fingerprint, rt.cfg.face.id,
                       t_start.strftime("%Y-%m-%d %H:%M:%S"), latest)
        return {"face": rt.cfg.face.id, **fp}

    @api.get("/opc/heatmap")
    async def opc_heatmap(hours: int = Query(heatmap.DEFAULT_HOURS, ge=1, le=heatmap.MAX_HOURS),
                          start: str | None = None, end: str | None = None,
                          side: Literal["left", "right"] = "left", rt=Depends(rt_dep)):
        """刀号标定辅助热力图：时间 × 支架号，格子取时间片内最小压力，叠加每刀与标定跳号。

        给了 start/end 就用起止时间（最长 7 天）；否则以最近一条分钟证据为终点往前取 hours 小时
        （演示面的业务时间不等于墙钟，不能用 now）。
        """
        face = rt.cfg.face.id
        correction_settings = await run(rt.db.get_settings, {cut_correction.KEY: []})
        t_end = heatmap.parse_time(end) if end else None
        t_start = heatmap.parse_time(start) if start else None
        if (end and t_end is None) or (start and t_start is None):
            raise HTTPException(422, "起止时间格式应为 YYYY-MM-DD HH:MM:SS")
        if t_end is None:
            latest = await run(rt.db.latest_minute, face)
            # 末个校正点可能在最后一条压力证据之后；默认窗口也须覆盖它。
            latest = max([latest or ""] + [item["time"] for item in correction_settings[cut_correction.KEY]])
            t_end = heatmap.parse_time(latest) if latest else datetime.now().replace(microsecond=0)
        if t_start is None:
            t_start = t_end - timedelta(hours=int(hours))
        if t_start >= t_end:
            raise HTTPException(422, "开始时间必须早于结束时间")
        if (t_end - t_start) > timedelta(hours=heatmap.MAX_HOURS):
            raise HTTPException(422, "时间范围最长 7 天")
        s_text, e_text = t_start.strftime(heatmap.FMT), t_end.strftime(heatmap.FMT)
        limit = int((t_end - t_start).total_seconds() // 60) + 10
        rows = await run(rt.db.list_minutes, face, s_text, e_text, limit)
        cuts = await run(rt.db.cuts_between, face, s_text, e_text)
        anchors = await run(rt.db.anchor_jumps_between, face, s_text, e_text)
        data = await run(lambda: heatmap.build_heatmap(
            rows, start=t_start, end=t_end, n_supports=int(rt.cfg.face.n_supports),
            side=side, cuts=cuts, anchors=anchors, corrections=correction_settings[cut_correction.KEY],
            # 与“低于该值视为移架/未初撑”的清洗口径一致，不另立阈值
            low_mpa=float(getattr(rt.cfg.clean, "min_valid_mpa", heatmap.DEFAULT_LOW_MPA))))
        return {"face": face, **data}

    @api.get("/opc/decisions")
    async def opc_decisions(limit: int = Query(500, ge=1, le=5000), rt=Depends(rt_dep)):
        """每 5 分钟判断的 score 时间轴；识别内核未运行时返回空。"""
        rec = getattr(rt, "recognizer", None)
        if rec is None:
            return {"face": rt.cfg.face.id, "items": []}
        rows = await run(lambda: list((getattr(rec, "st", {}) or {}).get("decisions") or [])[-limit:])
        return {"face": rt.cfg.face.id, "items": rows}

    @api.post("/faces/{face_id}/history")
    async def upload_face_history(face_id: str, request: Request,
                                  filename: str = Query(..., min_length=1)):
        """上传历史表并直接写入该面本地库。

        xlsx 只是导入格式：解析在内存里完成，不落盘；历史数据入的是 cuts 表，
        之后训练只读库。每个工作面只允许导入一次，改历史只能删面重建。
        """
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载到当前 serve，请先重启 serve 再导入历史")
        rt = registry.get(face_id)
        body = await request.body()
        # 整个“检查 → 入库 → 同步刀号”持有采集的 ingest_lock：采集循环的计刀要等导入完成，
        # 否则库里一有第一刀，“历史已导入”就成立，此时到来的实时刀仍按起始刀号 1 编号，
        # 和历史第 1 刀互相 INSERT OR IGNORE 丢掉一条；导入后的刀号同步也不会被判刀覆盖。
        # 同时串行化并发的重复上传（第二个请求在锁内才检查库里有没有刀）。
        async with (getattr(rt, "ingest_lock", None) or contextlib.nullcontext()):
            db_max = int(await run(rt.db.max_cut, face_id))
            if db_max > 0:
                raise HTTPException(
                    409, f"该工作面已有 {db_max} 刀历史数据，不允许重复导入；"
                         "如需更换历史数据，请删除工作面后重建")
            numbering = await run(rt.db.get_numbering, face_id)
            try:
                summary = await run(profile_service.import_xlsx, rt.cfg, rt.db, body, filename,
                                    face_id, store=store, numbering=numbering, log=log.info)
            except profile_service.ProfileError as exc:
                raise _profile_error(exc) from None
            # 导入后默认以数据文件最后一刀作为当前刀：库里编号状态已推到“末刀+1”，
            # 这里把已运行的识别器同步过去，并清掉旧预测。
            try:
                fresh = await run(rt.db.get_numbering, face_id)
                if (getattr(rt, "recognizer", None) is not None
                        and fresh.get("next_cut_no") is not None
                        and fresh.get("next_distance_m") is not None):
                    await run(rt.recognizer.set_anchor, int(fresh["next_cut_no"]),
                              float(fresh["next_distance_m"]))
                rt.svc.latest_prediction = None
            except Exception:
                log.exception("face=%s 导入后同步当前刀号失败", face_id)
        try:
            store.set_onboarding(face_id, "history_ready", "")
        except KeyError:
            pass
        return summary

    @api.post("/faces/{face_id}/bootstrap")
    async def bootstrap_face(face_id: str, req: BootstrapReq):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if face_id not in registry.face_ids:
            raise HTTPException(409, "该工作面尚未加载到当前 serve，请先重启 serve 再初始化")
        try:
            job = await run(jobs.submit, "bootstrap", face_id, force=req.force,
                            params={"algorithms": req.algorithms,
                                    "parallel": req.parallel})
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None
        return {"job": job}

    @api.post("/faces/{face_id}/reset")
    async def reset_face(face_id: str, req: ResetReq, request: Request):
        row = store.get_face(face_id)
        if row is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        if req.confirm != face_id:
            raise HTTPException(422, "confirm 必须等于工作面 id")
        active = store.active_job(face_id)
        if active is not None:
            raise HTTPException(409, detail={"message": "请先取消或等待训练任务",
                                             "job_id": active["id"]})
        await opc_tasks.stop(face_id)
        target = cfg.workspaces_dir / face_id
        if target.exists():
            try:
                await run(shutil.rmtree, target)
            except OSError as exc:
                raise HTTPException(409, f"删除失败：{exc}") from exc
        # 运行态也移除，避免列表/状态接口重新创建空业务库；重启后重新装配。
        registry.remove(face_id)
        store.audit("face.reset", face_id, {}, _client(request))
        return {"reset": True, "face": face_id, "deleted": str(target)}

    @api.post("/opc/maintenance")
    async def opc_maintenance(action: Literal["resume", "auto"],
                              face_id: str = Depends(face_dep)):
        rt = registry.get(face_id)
        rec = rt.cfg.recognizer
        start = int(rec.maintenance_start_hour) if rec else 0
        end = int(rec.maintenance_end_hour) if rec else 0
        if action == "resume":
            if start == end:
                raise HTTPException(409, "当前未启用检修窗口，无需恢复")
            if not opc_tasks.is_running(face_id):
                raise HTTPException(409, "该工作面 OPC 任务未运行；请先激活或检查初始化错误")
            clock = rt.opc_snapshot().get("clock") or {}
            raw_now = clock.get("opc") or clock.get("local")
            try:
                now = datetime.fromisoformat(str(raw_now)) if raw_now else datetime.now().astimezone()
            except (TypeError, ValueError):
                now = datetime.now().astimezone()
            until = next_maintenance_start(now, start, end)
            if until is None:
                raise HTTPException(409, "当前未启用检修窗口，无需恢复")
            with rt.opc_lock:
                rt.maintenance["mode"] = "resume"
                rt.maintenance["until"] = until.isoformat(timespec="seconds")
        else:
            with rt.opc_lock:
                rt.maintenance["mode"] = "auto"
                rt.maintenance["until"] = None
        rt.maintenance_event.set()
        return {"face": face_id, "action": action,
                "maintenance": rt.maintenance_snapshot()}

    @api.post("/system/restart", status_code=202)
    async def system_restart(req: RestartReq, request: Request):
        if not req.confirm:
            raise HTTPException(422, "需要 confirm=true")
        server = getattr(request.app.state, "uvicorn_server", None)
        supervised = os.environ.get("YYZJ_SUPERVISED") == "1"
        if server is None or not supervised:
            raise HTTPException(409, "未检测到 serve 守护进程；请关闭 serve 窗口后重新运行 serve.bat")
        if getattr(request.app.state, "restart_requested", False):
            return {"restarting": True, "already": True, "supervised": True,
                    "exit_code": RESTART_EXIT_CODE, "boot_id": BOOT_ID}
        request.app.state.restart_requested = True

        async def _shutdown():
            await asyncio.sleep(0.5)
            server.should_exit = True

        request.app.state.restart_task = asyncio.create_task(_shutdown())
        client = request.client.host if request.client else "-"
        log.info("收到 serve 重启请求：reason=%s client=%s", req.reason or "-", client)
        return {"restarting": True, "supervised": True, "exit_code": RESTART_EXIT_CODE,
                "boot_id": BOOT_ID}

    @api.post("/predict")
    async def predict(req: PredictReq, algorithm: str | None = Query(None), rt=Depends(rt_dep)):
        row = store.get_face(rt.face_id) or {}
        onboarding = str(row.get("onboarding") or "draft")
        if onboarding not in ("ready", "draft"):
            raise HTTPException(409, f"工作面尚未完成四算法训练（{onboarding}），不能预测")
        n = rt.cfg.face.n_supports
        enabled = enabled_algorithms(rt.cfg)
        algorithm = algorithm or primary_algorithm(rt.cfg)
        if algorithm not in ALGORITHMS:
            raise HTTPException(404, f"未注册的算法：{algorithm}")
        if algorithm not in enabled:
            raise HTTPException(404, f"算法未启用：{algorithm}（见工作面/全局算法配置）")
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
        # 目标刀与大屏推送同一口径（跳号标定后 = 标定的下一刀，gap_cuts 为缺口刀数）
        target = None if base is None else await run(rt.svc.target_cut_for, base)
        out = {"algorithm": algorithm, "model_version": ver, "base_cut": base,
               "target_cut": target,
               "gap_cuts": None if base is None else max(0, int(target) - int(base) - 1),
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

    @api.get("/predictions/{cut_no}")
    async def cut_predictions(cut_no: int, rt=Depends(rt_dep)):
        """当初对第 cut_no 刀做的预测（每个算法一条）。

        输出面板做“同一刀对比”（#K 实测 vs #K 预测）用；第 K+1 刀的预测只在
        预测面板显示，不从这里取。
        """
        preds = await run(rt.db.get_predictions, rt.cfg.face.id, int(cut_no))
        return {"face": rt.face_id, "cut_no": int(cut_no),
                "algorithms": {alg: {"values": p["values"],
                                     "model_version": p.get("model_version"),
                                     "base_cut": p.get("base_cut")}
                               for alg, p in preds.items()}}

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
                              from_cut: int | None = None, to_cut: int | None = None,
                              rt=Depends(rt_dep)):
        """单个支架的历史实测压力序列。

        未给范围时取**最近** limit 刀（工作面跑过 limit 刀之后，最早那几刀
        已经不是现场关心的数据）；给范围时按范围取。
        """
        if not 1 <= support <= rt.cfg.face.n_supports:
            raise HTTPException(422, f"支架号需在 1–{rt.cfg.face.n_supports}")
        if from_cut is None and to_cut is None:
            rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, limit=limit, desc=True))
            rows.reverse()
        else:
            rows = await run(lambda: rt.db.list_cuts(
                rt.cfg.face.id, from_cut, to_cut, limit=limit))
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

    # ---------- 导出：标准逐刀表，可直接从「历史数据」重新导入 ----------
    @api.get("/export")
    async def export_cuts(rt=Depends(rt_dep)):
        try:
            payload, filename = await run(export_service.export_bytes, rt.cfg, rt.db)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from None
        disposition = f"attachment; filename*=UTF-8''{quote(filename)}"
        return Response(
            content=payload,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": disposition},
        )

    @api.get("/surface")
    async def surface(limit: int = Query(300, ge=20, le=1000),
                      algorithm: str | None = Query(None), rt=Depends(rt_dep)):
        """工作面压力分布：历史 N 刀的实测矩阵 + 指定算法的未来 horizon 预测。"""
        algorithm = algorithm or primary_algorithm(rt.cfg)
        row = store.get_face(rt.face_id) or {}
        onboarding = str(row.get("onboarding") or "draft")
        if onboarding not in ("ready", "draft"):
            raise HTTPException(409, f"工作面尚未完成四算法训练（{onboarding}），不能生成曲面")
        rows = await run(lambda: rt.db.list_cuts(rt.cfg.face.id, limit=limit, desc=True))
        rows.reverse()
        items = []
        for c in rows:
            # 被驳回的刀与训练口径不一致，不画；待处理的刀照常画，前端悬停提示“待处理”
            if c["status"] == "rejected":
                continue
            items.append({
                "cut_no": c["cut_no"],
                "distance_m": c["distance_m"],
                "cut_time": c["cut_time"],
                "values": c["values"],
                "status": c["status"],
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
        alg = bundle.algorithm_of(rt.cfg.models_dir, version)
        if not await run(rt.db.activate_version, rt.cfg.face.id, version):
            raise HTTPException(404, "版本不存在或不可上线")
        await run(lambda: rt.svc.reload_model(force=True))
        if alg in rt.svc.unavailable:
            raise HTTPException(409, f"版本 {version} 已切换，但服务内加载失败：{rt.svc.unavailable[alg]}；"
                                     "请检查后重新选择版本")
        hub.publish(rt.face_id, "model_updated", rt.svc.model_info())
        hub.publish(rt.face_id, "algorithms_updated", rt.svc.algorithms_info())
        publish(await run(rt.svc.refresh_prediction), face_id=rt.face_id)
        return rt.svc.model_info(bundle.algorithm_of(rt.cfg.models_dir, version))

    @api.get("/recognizers")
    async def list_recognizers():
        """可选的识别器（扫描顶层 recognizers/）；加载失败的目录单独列出。"""
        from yyzj.ingest.recognizer import plugins
        return {"default": plugins.DEFAULT_ID, "items": plugins.listing(),
                "errors": plugins.load_errors()}

    def _recognizer_train_module(face_cfg):
        """面所选识别器的训练模块；不可训练 → 422，识别器缺失 → 409。"""
        from yyzj.ingest.recognizer import plugins
        try:
            return plugins.trainer(plugins.of_cfg(face_cfg))
        except plugins.NotTrainable as exc:
            raise HTTPException(422, str(exc)) from None
        except plugins.UnknownRecognizer as exc:
            raise HTTPException(409, str(exc)) from None

    @api.get("/faces/{face_id}/recognizer")
    async def get_face_recognizer(face_id: str):
        """当前识别器/识别模型（内置或面版本）、门槛进度和版本列表。"""
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        from yyzj.ingest.recognizer import registry as recognition_registry
        from yyzj.storage.db import Db

        rt = registry.get(face_id) if face_id in registry.face_ids else None
        face_cfg = rt.cfg if rt is not None else cfg.for_face(face_id)
        db = rt.db if rt is not None else Db(face_cfg.db_path)
        info = await run(recognition_registry.describe, face_cfg, db)
        if not info.get("trainable"):
            # 不可训练的识别器（如逐刀快照）：只返回概况，界面据此禁用训练入口
            return {"face": face_id, "current": info, "trainable": False,
                    "progress": None, "versions": [], "job": None,
                    "message": "该识别器无需识别模型训练"}
        recognizer_train = _recognizer_train_module(face_cfg)
        data = await run(recognizer_train.status, face_cfg, db)
        data["trainable"] = True
        data["face"] = face_id
        jobs = await run(store.list_jobs, face_id=face_id, kind="recognizer", limit=1)
        data["job"] = jobs[0] if jobs else None
        return data

    @api.post("/faces/{face_id}/recognizer/train")
    async def train_face_recognizer(face_id: str, req: RecognizerTrainReq):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        try:
            job = await run(jobs.submit, "recognizer", face_id, force=req.force)
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None
        return {"job": job}

    @api.post("/faces/{face_id}/recognizer/{version}/activate")
    async def activate_face_recognizer(face_id: str, version: str, request: Request):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        from yyzj.storage.db import Db

        rt = registry.get(face_id) if face_id in registry.face_ids else None
        face_cfg = rt.cfg if rt is not None else cfg.for_face(face_id)
        db = rt.db if rt is not None else Db(face_cfg.db_path)
        recognizer_train = _recognizer_train_module(face_cfg)
        try:
            result = await run(recognizer_train.activate, face_cfg, db, version)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        if rt is not None:
            rt.recognizer_reload.set()
        store.audit("face.recognizer.activate", face_id, {"version": version},
                    _client(request))
        return {"face": face_id, **result, "hot_reload": rt is not None}

    @api.post("/faces/{face_id}/recognizer/builtin")
    async def use_builtin_recognizer(face_id: str, request: Request):
        if store.get_face(face_id) is None:
            raise HTTPException(404, f"未知工作面：{face_id}")
        from yyzj.storage.db import Db

        rt = registry.get(face_id) if face_id in registry.face_ids else None
        face_cfg = rt.cfg if rt is not None else cfg.for_face(face_id)
        db = rt.db if rt is not None else Db(face_cfg.db_path)
        recognizer_train = _recognizer_train_module(face_cfg)
        result = await run(recognizer_train.deactivate, face_cfg, db)
        if rt is not None:
            rt.recognizer_reload.set()
        store.audit("face.recognizer.builtin", face_id, result, _client(request))
        return {"face": face_id, **result, "hot_reload": rt is not None}

    @api.get("/train/requests")
    async def train_requests(rt=Depends(rt_dep)):
        return await run(jobs.list, face_id=rt.face_id, kind="train")

    @api.post("/train")
    async def train(req: TrainReq, rt=Depends(rt_dep)):
        enabled = enabled_algorithms(rt.cfg)
        if not enabled:
            raise HTTPException(422, "工作面未配置启用算法")
        # 未指定 algorithm = 训练全部启用算法；params.algorithms 由 trainer 解析为一批任务。
        algorithms = [req.algorithm] if req.algorithm else list(enabled)
        for algorithm in algorithms:
            if algorithm not in enabled:
                raise HTTPException(422, f"算法未启用：{algorithm}（见工作面配置）")
        params = {"algorithms": algorithms, "parallel": bool(rt.cfg.train.parallel_training)}
        try:
            job = await run(jobs.submit, "train", rt.face_id,
                            algorithm=algorithms[0], mode=req.mode, params=params)
        except profile_service.ProfileError as exc:
            raise _profile_error(exc) from None
        hub.publish(rt.face_id, "train_progress", {"stage": "queued", "mode": req.mode,
                                                   "algorithms": algorithms,
                                                   "message": f"训练请求已提交：{', '.join(algorithms)}"})
        return {"id": job["id"], "status": "queued", "algorithms": algorithms, "job": job}

    # ---------- 任务 / 训练器 / 系统 ----------
    @api.get("/jobs")
    async def list_jobs(face: str | None = None, kind: str | None = None,
                        status: str | None = None,
                        limit: int = Query(100, ge=1, le=500)):
        return await run(jobs.list, face_id=face, kind=kind, status=status, limit=limit)

    @api.get("/jobs/{job_id}")
    async def get_job(job_id: int):
        job = await run(jobs.get, job_id)
        if job is None:
            raise HTTPException(404, "任务不存在")
        job = dict(job)
        job["log_tail"] = await run(jobs.tail, job_id, 200)
        return job

    @api.post("/jobs/{job_id}/cancel")
    async def cancel_job(job_id: int):
        try:
            return await run(jobs.cancel, job_id)
        except KeyError:
            raise HTTPException(404, "任务不存在") from None

    @api.get("/jobs/{job_id}/log")
    async def job_log(job_id: int, lines: int = Query(200, ge=1, le=2000)):
        try:
            return {"job_id": job_id, "text": await run(jobs.tail, job_id, lines)}
        except KeyError:
            raise HTTPException(404, "任务不存在") from None

    @api.get("/trainer")
    async def trainer_status():
        row = await run(store.get_process, "trainer", "")
        return {"running": supervisor.trainer_running(), "process": row,
                "queued": len(await run(store.list_jobs, kind=None, status="queued", limit=500)),
                "running_jobs": len(await run(store.list_jobs, kind=None, status="running", limit=500))}

    @api.post("/trainer/start")
    async def trainer_start():
        await run(supervisor.ensure_trainer)
        return {"running": True, "process": await run(store.get_process, "trainer", "")}

    @api.post("/trainer/stop")
    async def trainer_stop():
        await run(supervisor.stop_trainer)
        return {"running": False}

    @api.get("/system/config")
    async def system_config():
        sections = await run(store.list_global)
        # 旧配置库可能还没有新增的字段；展示时合并代码默认值，保存后即落库。
        defaults = default_global_sections()
        for name, item in list(sections.items()):
            base = dict(defaults.get(name) or {})
            base.update(item.get("data") or {})
            for key in REMOVED_GLOBAL_KEYS.get(name, ()):
                base.pop(key, None)
            sections[name] = {**item, "data": base}
        return {"sections": sections,
                "digest": store.global_digest(),
                "boot_digest": app.state.boot_digest,
                "restart_required": store.global_digest() != app.state.boot_digest}

    @api.put("/system/config/{section}")
    async def update_system_config(section: str, req: GlobalConfigReq):
        if section not in GLOBAL_SECTIONS:
            raise HTTPException(404, f"未知配置段：{section}")
        if section == "app" and "faces_dir" in req.data:
            raise HTTPException(422, "faces_dir 已移除；工作面配置在数据库 faces 表")
        try:
            saved = await run(store.update_global, section, req.data, req.revision)
        except RevisionConflict as exc:
            raise _conflict(exc) from None
        return {"saved": True, "section": section, "revision": saved["revision"],
                "restart_required": True}

    @api.post("/system/reset")
    async def system_reset(req: ResetReq, request: Request):
        if req.confirm != "RESET-ALL":
            raise HTTPException(422, "confirm 必须是 RESET-ALL")
        await opc_tasks.stop_all()
        trainer_was_running = supervisor.trainer_running()
        await run(supervisor.stop_trainer)
        target = cfg.workspaces_dir
        if target.exists():
            try:
                await run(shutil.rmtree, target)
            except OSError as exc:
                raise HTTPException(409, f"删除失败：{exc}") from exc
        for face_id in list(registry.face_ids):
            registry.remove(face_id)
        if trainer_was_running:
            with contextlib.suppress(Exception):
                await run(supervisor.ensure_trainer)
        store.audit("system.reset", None, {}, _client(request))
        return {"reset": True, "deleted": str(target)}

    @api.get("/system/logs")
    async def system_logs(name: str = Query("serve", pattern="^(serve|trainer)$"),
                          lines: int = Query(200, ge=1, le=2000)):
        path = cfg.var_dir / "logs" / f"{name}.log"
        if not path.is_file():
            return {"name": name, "text": ""}
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return {"name": name, "text": "\n".join(content[-lines:])}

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
        # 在构建快照前拍照：之后发布的消息 seq 一定大于它，会走增量队列；
        # 快照已包含的状态若又被重放，前端按 seq<=last_seq 忽略。
        last_seq = hub.current_seq(face_id)
        client = f"{ws.client.host}:{ws.client.port}" if ws.client else "未知"
        log.info("WebSocket 客户端连接：%s（face=%s，在线 %d）", client, face_id, hub.count)
        try:
            t0 = time.perf_counter()
            snap = await run(rt.svc.status)
            latest = await run(rt.db.recent_cuts, rt.cfg.face.id, 1)
            snap.update({"reading": ({**_cut_summary(latest[0]), "values": latest[0]["values"]}
                                     if latest else None),
                         "prediction": rt.svc.latest_prediction, "alerts": list(rt.svc.alerts)[:20],
                         # 当前采集周期内的实时轮廓：刷新页面/重连后实测曲线不必等到下一刀
                         "live": rt.opc_snapshot().get("live"),
                         "last_seq": last_seq})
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
        @app.get("/{path:path}", include_in_schema=False)
        async def spa_fallback(path: str):
            if path.startswith(("api/", "ws/", "docs", "openapi.json", "redoc")):
                raise HTTPException(404)
            # 解析后必须仍在 dist 内：否则 /..%2F..%2Fconfig/yyzj.db 能读到站点目录之外的文件（含 OPC 密码）
            target = (dist / path).resolve()
            if path and target.is_file() and target.is_relative_to(dist.resolve()):
                return FileResponse(target)
            return FileResponse(dist / "index.html")

        # 最后挂载静态资源；上面的 SPA fallback 保证 /faces/<id> 刷新不 404。
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    else:
        log.warning("未找到 web/dist，大屏不可用；请先执行：cd web && npm install && npm run build")
    return app
