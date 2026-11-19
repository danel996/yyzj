"""工作面配置的校验、序列化与运行态合并。

配置的唯一事实源是中心配置库；本模块不再读写 TOML。
"""
from __future__ import annotations

import copy
import logging
import time
from dataclasses import asdict
from pathlib import Path
from string import Formatter
from typing import Any

import numpy as np

from yyzj.config import FACE_ID_RE, Config, FaceProfile, _profile_from_dict
from yyzj.core.algorithms import ALGORITHMS, DEFAULT_MAIN, enabled_algorithms
from yyzj.ingest.recognizer import registry as recognition_registry

log = logging.getLogger("yyzj.profiles")

_WARNED: dict[str, float] = {}
_WARN_EVERY_SECONDS = 600.0


def _warn_throttled(key: str, message: str, *args) -> None:
    """读面库/模型状态失败：记一条带堆栈的 WARNING，同一 key 每 10 分钟最多一次。

    工作面列表由页面每 5 秒轮询一次；以前这些读取失败被静默吞掉，界面只会显示
    “未导入历史/未就绪”，大屏门禁也被拦住，现场无从查原因；又不能每次轮询都刷一遍日志。
    """
    now = time.monotonic()
    if now - _WARNED.get(key, -_WARN_EVERY_SECONDS) < _WARN_EVERY_SECONDS:
        return
    _WARNED[key] = now
    log.warning(message, *args, exc_info=True)

POINTS = ["左前立柱压力", "右前立柱压力"]
OPTIONAL_RECOGNIZER = ("threshold", "min_gap_bins", "valid_ratio_min")
HOT_FIELDS = {
    "source.url", "source.namespace_index", "source.timeout_seconds",
    "source.node_id_template", "source.index_start", "source.index_end",
    "source.index_step", "source.point_ids", "source.refresh_seconds",
    "source.time_step_seconds", "source.tag",
    "source.demo_cut_seconds", "source.demo_interval_seconds",
    "recognizer.maintenance_start_hour", "recognizer.maintenance_end_hour",
    "recognizer.threshold", "recognizer.min_gap_bins", "recognizer.valid_ratio_min",
}
RESTART_FIELDS = {
    "algorithms", "step_m", "recognizer.state",
    "recognizer.decision_minutes", "recognizer.start_cut", "recognizer.base_distance_m",
    "recognizer.pressure_min", "recognizer.pressure_max", "recognizer.fill_value",
}
BLOCKED_FIELDS = {"id", "n_supports", "source.type", "source.node_id_mode", "source.points"}


class ProfileError(Exception):
    def __init__(self, errors: list[dict] | str, warnings: list[dict] | None = None, status: int = 422):
        if isinstance(errors, str):
            errors = [{"field": "profile", "message": errors}]
        self.errors = errors
        self.warnings = warnings or []
        self.status = status
        super().__init__(errors[0]["message"] if errors else "profile 错误")


def payload_of(profile: FaceProfile) -> dict:
    source = asdict(profile.source)
    source["password_configured"] = bool(source.get("password"))
    source["password"] = ""
    return {
        **asdict(profile.face),
        "algorithms": list(profile.algorithms or []),
        "source": source,
        "recognizer": asdict(profile.recognizer) if profile.recognizer else None,
        "onboarding": profile.onboarding,
        "onboarding_reason": profile.onboarding_reason,
        "history_meta": profile.history_meta,
        "overrides": profile.overrides,
        "revision": int(profile.revision or 0),
    }


def profile_from_payload(payload: dict) -> FaceProfile:
    data = dict(payload)
    data.pop("revision", None)
    source = data.get("source")
    if isinstance(source, dict):
        # password_configured 是只读派生字段，不属于持久化配置
        data["source"] = {k: v for k, v in source.items() if k != "password_configured"}
    if not data.get("algorithms"):
        data["algorithms"] = None
    path = Path(str(data.get("id") or "profile"))
    profile, _ = _profile_from_dict(data, path)
    return profile


def with_normalized_state(profile: FaceProfile, cfg: Config) -> FaceProfile:
    """把 recognizer.state 规范化成与运行时一致的写法（旧库里的绝对路径改相对/当前位置）。

    详情接口、校验和更新时的“现有配置/新配置”都必须用同一种写法，否则旧库的工作面
    保存时会把路径的两种写法当成“修改了 state”而被拒绝。
    """
    if profile.recognizer is not None:
        from yyzj.config import normalize_state_path
        profile.recognizer.state = normalize_state_path(
            profile.recognizer.state, profile.face.id, cfg.workspaces_dir, cfg.base_dir)
    return profile


def _dotted(dct: dict, prefix: str = "") -> dict:
    out = {}
    for key, value in dct.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_dotted(value, f"{name}."))
        else:
            out[name] = value
    return out


def diff_profiles(current: FaceProfile, new: FaceProfile) -> dict:
    old = _dotted(payload_of(current))
    now = _dotted(payload_of(new))
    old.pop("revision", None)
    now.pop("revision", None)
    # state 的绝对/相对两种写法指向同一个文件时不算变更（旧库存绝对路径，新建的存相对路径）
    a, b = old.get("recognizer.state"), now.get("recognizer.state")
    if isinstance(a, str) and isinstance(b, str) and a != b:
        base = Path(__file__).resolve().parent.parent
        if (base / a).resolve() == (base / b).resolve():
            now["recognizer.state"] = a
    # 启用算法是集合语义：客户端传的顺序可以和运行时不同，不能因此每次保存都要求重启
    for side in (old, now):
        if isinstance(side.get("algorithms"), list):
            side["algorithms"] = sorted(side["algorithms"])
    changed = {key for key in set(old) | set(now) if old.get(key) != now.get(key)}
    blocked = sorted(changed & BLOCKED_FIELDS)
    restart = sorted(changed & RESTART_FIELDS)
    hot = sorted(changed & HOT_FIELDS)
    display = sorted(changed - BLOCKED_FIELDS - RESTART_FIELDS - HOT_FIELDS)
    return {"display": display, "hot": hot, "restart_required": restart, "blocked": blocked}


def _add(errors: list[dict], field: str, message: str) -> None:
    errors.append({"field": field, "message": message})


def _template_fields(template: str) -> set[str]:
    try:
        return {name for _, name, _, _ in Formatter().parse(template) if name}
    except ValueError:
        return set()


def _state_errors(cfg: Config, profile: FaceProfile, *, has_cuts: bool = True) -> list[dict]:
    """has_cuts=False（库里还没有刀，即历史未导入）时不拦起始刀号/距离：
    保存时 state 会按新起点重排（见 app.update_face），导入前的候选刀从未入库。"""
    errors: list[dict] = []
    r = profile.recognizer
    if r is None:
        return errors
    path = cfg.path(r.state)
    if not path.is_file():
        return errors
    try:
        from yyzj.ingest.recognizer.tracker import load_state
        st, _ = load_state(path)
        if st is None:
            return errors
    except Exception as exc:
        _add(errors, "recognizer.state", f"识别 state 无法读取：{exc}")
        return errors
    checks = (
        ("supports", int(profile.face.n_supports), "支架数"),
        ("advance", float(profile.face.step_m), "单刀推进距离"),
        ("decision_minutes", int(r.decision_minutes), "判断周期"),
        ("pressure_min", float(r.pressure_min), "压力下界"),
        ("pressure_max", float(r.pressure_max), "压力上界"),
        ("fill_value", float(r.fill_value), "补齐值"),
    )
    for key, expected, label in checks:
        if key in st and st[key] != expected:
            _add(errors, "recognizer.state",
                 f"识别 state 的{label}（{st[key]}）与配置（{expected}）不一致；请重置 state 或新建工作面")
    if st.get("events") and has_cuts:
        if "start_cut" in st and int(st["start_cut"]) != int(r.start_cut):
            _add(errors, "recognizer.start_cut", "已有候选刀，起始刀号不能修改；请重置 state")
        if "base_distance_m" in st and float(st["base_distance_m"]) != float(r.base_distance_m):
            _add(errors, "recognizer.base_distance_m", "已有候选刀，起始距离不能修改；请重置 state")
    return errors


def _apply_demo_pace(payload: dict, errors: list[dict]) -> None:
    """演示出刀间隔：校验范围，并**就地**把采集周期改写为推算值（保存的就是这份 payload）。

    只允许 mock 面设置；设置后 time_step_seconds 置 0（业务时钟改由 demo_pace 推算）。
    """
    from yyzj.ingest import demo_pace

    source = payload.get("source")
    if not isinstance(source, dict):
        return
    for name in ("demo_cut_seconds", "demo_interval_seconds"):
        try:
            source[name] = float(source.get(name) or 0.0)
        except (TypeError, ValueError):
            _add(errors, f"source.{name}", f"{name} 必须是数字")
            source[name] = 0.0
    cut = source["demo_cut_seconds"]
    interval = source["demo_interval_seconds"]
    is_mock = str(source.get("tag") or "") == "mock"
    if not is_mock:
        if cut > 0 or interval > 0:
            _add(errors, "source.demo_cut_seconds", "演示出刀间隔只用于 mock 演示面；现场面不允许设置")
        return
    if interval < 0:
        _add(errors, "source.demo_interval_seconds", "业务刀间隔不能为负；0 表示取历史中位数")
    if cut <= 0:
        if interval > 0:
            _add(errors, "source.demo_interval_seconds", "业务刀间隔须与演示出刀间隔一起设置")
        return
    if not (demo_pace.CUT_SECONDS_MIN <= cut <= demo_pace.CUT_SECONDS_MAX):
        _add(errors, "source.demo_cut_seconds",
             f"演示出刀间隔须在 {demo_pace.CUT_SECONDS_MIN:g}–{demo_pace.CUT_SECONDS_MAX:g} 秒")
        return
    source["refresh_seconds"] = demo_pace.refresh_for(cut)
    source["time_step_seconds"] = 0.0


def validate_payload(cfg: Config, payload: dict, face_id: str | None = None,
                     registry=None, store=None) -> dict:
    """校验 profile；返回 errors/warnings/normalized/impact。"""
    errors: list[dict] = []
    warnings: list[dict] = []
    current = None
    runtime_profile = None
    current_row = store.get_face(face_id) if (store is not None and face_id) else None
    if current_row is not None:
        try:
            current = with_normalized_state(profile_from_payload(current_row), cfg)
            current.revision = int(current_row.get("revision") or 0)
        except Exception as exc:
            _add(errors, "profile", f"现有配置无法解析：{exc}")
    if registry is not None and face_id in registry.face_ids:
        rt = registry.get(face_id)
        runtime_profile = FaceProfile(
            face=copy.deepcopy(rt.cfg.face), source=copy.deepcopy(rt.cfg.source),
            recognizer=copy.deepcopy(rt.cfg.recognizer),
            algorithms=enabled_algorithms(rt.cfg), revision=rt.revision,
        )
    fid = str(payload.get("id") or "").strip()
    if not FACE_ID_RE.match(fid):
        _add(errors, "id", "id 只能包含字母、数字、下划线、短横线，长度 1–64")
    if face_id and fid != face_id:
        _add(errors, "id", "已有工作面不允许修改 id；请新建工作面")
    if current_row is not None and int(payload.get("n_supports") or 0) != int(current_row["n_supports"]):
        _add(errors, "n_supports", "已有工作面不允许修改 n_supports；请新建工作面或重置工作区")
    if face_id is None and store is not None and store.get_face(fid) is not None:
        _add(errors, "id", f"工作面已存在：{fid}")

    _apply_demo_pace(payload, errors)

    try:
        data = dict(payload)
        source = data.get("source")
        if isinstance(source, dict):
            data["source"] = {k: v for k, v in source.items() if k != "password_configured"}
        if not data.get("algorithms"):
            data["algorithms"] = None
        profile, unknown = _profile_from_dict(data, Path(fid or "profile"))
    except Exception as exc:
        _add(errors, "profile", str(exc))
        return {"ok": False, "errors": errors, "warnings": warnings,
                "normalized": None,
                "impact": {"display": [], "hot": [], "restart_required": [], "blocked": []},
                "unknown_keys": []}

    src = profile.source
    r = profile.recognizer
    assert r is not None
    if [str(x) for x in (src.points or [])] != POINTS:
        _add(errors, "source.points", "点位必须恰好是左前立柱压力、右前立柱压力，且顺序不可变")
    point_ids = src.point_ids or {}
    for point in POINTS:
        if not str(point_ids.get(point) or "").strip():
            warnings.append({"field": "source.point_ids",
                             "message": f"缺少点位映射：{point}，将使用点位中文名作为 NodeId 后缀"})
    template = str(src.node_id_template or "")
    fields = _template_fields(template)
    allowed = {"namespace", "index", "index_num", "point", "point_id"}
    if fields - allowed:
        _add(errors, "source.node_id_template", f"包含未知占位符：{', '.join(sorted(fields - allowed))}")
    if "index" not in fields:
        _add(errors, "source.node_id_template", "必须包含 {index}")
    if not ({"point_id", "point"} & fields):
        _add(errors, "source.node_id_template", "必须包含 {point_id} 或 {point}")
    if str(src.node_id_mode).lower() != "string":
        _add(errors, "source.node_id_mode", "当前只支持 node_id_mode = string")
    if not str(src.url or "").startswith("opc.tcp://"):
        _add(errors, "source.url", "OPC 地址必须以 opc.tcp:// 开头")
    if int(src.namespace_index) < 0:
        _add(errors, "source.namespace_index", "namespace_index 不能为负")
    if float(src.timeout_seconds) <= 0:
        _add(errors, "source.timeout_seconds", "timeout_seconds 必须大于 0")
    refresh = float(src.refresh_seconds)
    if refresh < 0.2:
        _add(errors, "source.refresh_seconds", "refresh_seconds 不能小于 0.2 秒")
    elif refresh < 1 and str(src.tag or "") != "mock":
        _add(errors, "source.refresh_seconds",
             "现场 OPC 采集周期不能小于 1 秒；小于 1 秒只用于 mock/测试数据源")
    if int(src.index_step) < 1:
        _add(errors, "source.index_step", "index_step 必须 >= 1")
    count = len(range(int(src.index_start), int(src.index_end) + 1, int(src.index_step)))
    if count != int(profile.face.n_supports):
        _add(errors, "source.index_end",
             f"支架范围实际数量 {count} 与 n_supports={profile.face.n_supports} 不一致")
    if src.tag not in ("opcua", "mock"):
        _add(errors, "source.tag", "tag 只能是 opcua 或 mock")
    if src.tag != "mock" and float(src.time_step_seconds or 0) > 0:
        _add(errors, "source.time_step_seconds", "生产面不允许 time_step_seconds > 0；该字段只用于 mock")

    from yyzj.ingest.recognizer import plugins as recognizer_plugins
    known = recognizer_plugins.scan()
    if str(r.id) not in known:
        reason = recognizer_plugins.load_errors().get(str(r.id))
        _add(errors, "recognizer.id",
             f"识别器 {r.id} 不存在或加载失败{('：' + reason) if reason else ''}；"
             f"可选：{', '.join(known) or '无'}")

    if not (0 <= int(r.maintenance_start_hour) <= 23 and 0 <= int(r.maintenance_end_hour) <= 23):
        _add(errors, "recognizer.maintenance_start_hour", "检修小时必须在 0–23")
    if int(r.maintenance_start_hour) != 0 or int(r.maintenance_end_hour) != 0:
        if int(r.maintenance_start_hour) == int(r.maintenance_end_hour):
            _add(errors, "recognizer.maintenance_end_hour",
                 "非 0 检修窗口的起止小时不能相同；不启用请用 0/0")
    if float(r.pressure_min) >= float(r.pressure_max):
        _add(errors, "recognizer.pressure_min", "pressure_min 必须小于 pressure_max")
    if not (float(r.pressure_min) <= float(r.fill_value) <= float(r.pressure_max)):
        _add(errors, "recognizer.fill_value", "fill_value 必须在压力有效范围内")
    for name in ("threshold", "valid_ratio_min"):
        value = getattr(r, name)
        if value is not None and not (0 <= float(value) <= 1):
            _add(errors, f"recognizer.{name}", f"{name} 必须在 0–1")
    if r.min_gap_bins is not None and int(r.min_gap_bins) < 0:
        _add(errors, "recognizer.min_gap_bins", "min_gap_bins 不能为负")
    if float(profile.face.step_m) <= 0:
        _add(errors, "step_m", "step_m 必须大于 0")
    if profile.face.support_spacing_m is not None and float(profile.face.support_spacing_m) <= 0:
        _add(errors, "support_spacing_m", "support_spacing_m 必须大于 0")
    if (profile.face.face_length_m is not None and profile.face.support_spacing_m is not None
            and abs(float(profile.face.face_length_m)
                    - float(profile.face.n_supports) * float(profile.face.support_spacing_m)) > 0.02
            * max(1.0, float(profile.face.face_length_m))):
        _add(errors, "face_length_m", "face_length_m 与 n_supports × support_spacing_m 不一致")
    if not (profile.algorithms or []):
        warnings.append({"field": "algorithms", "message": "未指定 algorithms，将沿用全局 [algorithm]"})
    bad = [a for a in (profile.algorithms or []) if a not in ALGORITHMS]
    if bad:
        _add(errors, "algorithms", f"未注册的算法：{', '.join(bad)}")

    if r.state:
        try:
            cfg.path(r.state).resolve().relative_to(
                (cfg.workspaces_dir / profile.face.id).resolve())
        except (OSError, ValueError):
            _add(errors, "recognizer.state",
                 f"state 必须位于 {cfg.workspaces_dir / profile.face.id} 内")

    state_path = cfg.path(r.state)
    if store is not None:
        for other in store.list_faces():
            if other["id"] == fid:
                continue
            rec = other.get("recognizer") or {}
            if rec.get("state") and cfg.path(rec["state"]).resolve() == state_path.resolve():
                _add(errors, "recognizer.state", f"state 与 {other['id']} 共用；每个工作面必须独立")
                break
    has_cuts = True
    if registry is not None and face_id in registry.face_ids:
        try:
            has_cuts = int(registry.get(face_id).db.max_cut(face_id)) > 0
        except Exception:
            _warn_throttled(f"{face_id}:validate_max_cut", "face=%s 校验时读取库内刀数失败，按已有刀处理", face_id)
            has_cuts = True
    errors.extend(_state_errors(cfg, profile, has_cuts=has_cuts))

    # 历史数据以本地库为真相源：只用导入时记下的体检元数据校验支架数，
    # 不再回读 xlsx（上传后也不保留运行副本）。
    meta = profile.history_meta or {}
    hist_supports = meta.get("n_supports")
    if hist_supports is not None and int(hist_supports) != int(profile.face.n_supports):
        _add(errors, "history_xlsx",
             f"历史表支架列数 {hist_supports} 与 n_supports={profile.face.n_supports} 不一致")

    if registry is not None and face_id in registry.face_ids:
        rt = registry.get(face_id)
        try:
            max_cut = rt.db.max_cut(face_id)
        except Exception:
            _warn_throttled(f"{face_id}:validate_start_cut", "face=%s 校验起始刀号时读取库内刀数失败", face_id)
            max_cut = 0
        if max_cut and int(r.start_cut) <= int(max_cut):
            warnings.append({"field": "recognizer.start_cut",
                             "message": f"起始刀号 <= 数据库最大刀号 {max_cut}，可能冲突"})

    base_profile = runtime_profile if runtime_profile is not None else current
    impact = (
        diff_profiles(base_profile, profile) if base_profile is not None
        else {"display": [], "hot": [], "restart_required": ["profile"], "blocked": []}
    )
    if unknown:
        warnings.append({"field": "profile", "message": f"包含未识别字段：{', '.join(unknown)}"})
    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "normalized": payload_of(profile),
        "impact": impact,
        "unknown_keys": unknown,
    }


def _prediction_ready(cfg: Config, db) -> dict[str, bool]:
    from yyzj.core import bundle
    out = {}
    for alg in enabled_algorithms(cfg):
        active = db.active_version(cfg.face.id, alg)
        out[alg] = bool(active and bundle.validate(cfg.models_dir, active["version"], cfg, alg)[0])
    return out


def _training_state(store, row: dict, rt, prediction_ready: dict[str, bool],
                    selected: list[str]) -> dict:
    """首页四步流程“训练”步骤的唯一口径。

    初次训练、部分失败、提交中断、后台重训都用同一组状态表达；
    进入大屏只看 ready == total，不单独信任任务状态。
    """
    # 历史是否已入库只看库里的刀数；“history_xlsx”字段只保留来源文件名，不参与判定。
    history_cuts = 0
    if rt is not None:
        try:
            history_cuts = int(rt.db.max_cut(row["id"]))
        except Exception:
            _warn_throttled(f"{row['id']}:onboarding_max_cut",
                            "face=%s 读取库内刀数失败，门禁会按“未导入历史”处理", row["id"])
            history_cuts = 0
    history_imported = history_cuts > 0
    total = len(selected)
    missing = [alg for alg in selected if not prediction_ready.get(alg)]
    ready = total - len(missing)
    active = store.active_job(row["id"])
    latest = None
    if active is None:
        jobs = store.list_jobs(face_id=row["id"], limit=1)
        latest = jobs[0] if jobs else None

    if not history_imported:
        state = "no_history"
        active = latest = None
        missing = list(selected)
    elif rt is None:
        # 工作面尚未加载：无法判断模型就绪，卡片会先提示重启 serve。
        state = "unloaded"
        active = latest = None
        ready = 0
        missing = list(selected)
    elif active is not None:
        state = "running"
    elif total > 0 and not missing:
        state = "done"
    elif ready > 0:
        state = "partial"
    elif latest is not None and latest["status"] in ("failed", "interrupted"):
        state = "failed"
    elif latest is not None and latest["status"] == "cancelled":
        state = "cancelled"
    elif latest is not None and latest["status"] == "succeeded":
        # 任务成功但所选算法全部被跳过（例如初始化失败）
        state = "failed"
    else:
        state = "not_started"

    job = active or latest
    return {
        "state": state,
        "job_id": int(job["id"]) if job else None,
        "job_status": job["status"] if job else None,
        "progress": float(job["progress"]) if job else 0.0,
        "message": job.get("message") if job else None,
        "ready": ready,
        "total": total,
        "missing": missing,
        "retryable": state in ("not_started", "failed", "cancelled", "partial"),
    }


def list_faces(cfg: Config, store, registry=None, opc_tasks=None) -> list[dict]:
    rows: list[dict] = []
    for row in store.list_faces():
        row = dict(row)
        rt = registry.get(row["id"]) if (registry is not None and row["id"] in registry.face_ids) else None
        loaded = rt is not None
        runtime = rt.opc_snapshot() if rt is not None else {}
        restart = not loaded
        if loaded and int(rt.revision or 0) != int(row.get("revision") or 0):
            restart = True
        prediction_ready: dict[str, bool] = {}
        history_cuts = None
        pending_count = None
        spark: list[float] = []
        spark_pred: list[float | None] = []
        spark_cut = None
        if rt is not None:
            # 三项互相独立：一项失败不应让另外两项一起丢失（以前同一个 try 里静默吞掉）
            try:
                history_cuts = rt.db.max_cut(row["id"])
            except Exception:
                _warn_throttled(f"{row['id']}:list_max_cut", "face=%s 工作面列表读取库内刀数失败", row["id"])
            try:
                prediction_ready = _prediction_ready(rt.cfg, rt.db)
            except Exception:
                _warn_throttled(f"{row['id']}:list_ready", "face=%s 工作面列表读取模型就绪状态失败", row["id"])
            try:
                pending_count = int(rt.db.count_status(row["id"], "pending"))
            except Exception:
                _warn_throttled(f"{row['id']}:list_pending", "face=%s 工作面列表读取待处理数失败", row["id"])
            try:
                recent = rt.db.recent_cuts(row["id"], 20)
                used_cuts: list[int] = []
                for cut in recent:
                    vals = [float(v) for v in (cut.get("values") or [])
                            if isinstance(v, (int, float)) and not isinstance(v, bool)]
                    if vals:
                        spark.append(round(max(vals), 2))
                        used_cuts.append(int(cut["cut_no"]))
                if recent:
                    spark_cut = int(recent[-1]["cut_no"])
                if used_cuts:
                    try:
                        pred = rt.db.prediction_peaks(
                            row["id"], DEFAULT_MAIN, min(used_cuts), max(used_cuts))
                        spark_pred = [pred.get(cut_no) for cut_no in used_cuts]
                    except Exception:
                        spark_pred = []
            except Exception:
                _warn_throttled(f"{row['id']}:list_spark", "face=%s 工作面列表读取迷你曲线失败", row["id"])
        clock = runtime.get("clock") if isinstance(runtime.get("clock"), dict) else {}
        try:
            face_cfg = rt.cfg if loaded else cfg.for_face(row["id"])
            recognizer_info = recognition_registry.describe(face_cfg, rt.db if loaded else None)
        except Exception:
            recognizer_info = {"source": "builtin", "version": None, "ready": False,
                               "warning": "", "face": "", "n_supports": None,
                               "trained_period": None,
                               "path": str(recognition_registry.builtin_model_path())}
        model_ready = bool(recognizer_info.get("ready"))
        selected = list(row.get("algorithms") or (enabled_algorithms(rt.cfg) if rt else []))
        training = _training_state(store, row, rt, prediction_ready, selected)
        onboarding = str(row.get("onboarding") or "draft")
        missing_algorithms = [alg for alg in selected if not prediction_ready.get(alg)]
        ready = onboarding == "ready" and not missing_algorithms
        reason = (row.get("onboarding_reason") or "")
        if not reason and missing_algorithms:
            reason = "未就绪算法：" + "、".join(missing_algorithms)
        rows.append({
            "id": row["id"],
            "name": row["name"],
            "n_supports": int(row["n_supports"]),
            "step_m": float(row["step_m"]),
            "support_spacing_m": row.get("support_spacing_m"),
            "face_length_m": row.get("face_length_m"),
            "url": str((row.get("source") or {}).get("url") or ""),
            "tag": str((row.get("source") or {}).get("tag") or ""),
            "algorithms": selected,
            "revision": int(row.get("revision") or 0),
            "loaded": loaded,
            "onboarding": onboarding,
            "ready": ready,
            "missing_algorithms": missing_algorithms,
            "reason": reason,
            "running": bool(opc_tasks.is_running(row["id"])) if opc_tasks is not None else False,
            "connected": bool(runtime.get("connected")),
            "maintenance_paused": bool(runtime.get("maintenance_paused")),
            "model_ready": model_ready,
            "recognizer": recognizer_info,
            "prediction_ready": prediction_ready,
            "training": training,
            "history_cuts": history_cuts,
            "history_imported": bool(history_cuts),
            "source_configured": bool((row.get("source") or {}).get("configured", True)),
            "pending_count": pending_count,
            "spark": spark,
            "spark_pred": spark_pred,
            "spark_cut": spark_cut,
            "last_read_at": runtime.get("last_read_at"),
            "clock_offset_seconds": clock.get("offset_seconds"),
            "last_error": runtime.get("last_error"),
            "restart_required": restart,
            "default": bool(registry and registry.default_face == row["id"]),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        })
    return rows


def detail(cfg: Config, store, registry, opc_tasks, face_id: str) -> dict:
    row = store.get_face(face_id)
    if row is None:
        raise ProfileError([{"field": "profile", "message": "工作面不存在"}], status=404)
    try:
        profile = with_normalized_state(profile_from_payload(row), cfg)
    except Exception as exc:
        raise ProfileError([{"field": "profile", "message": str(exc)}]) from exc
    profile.revision = int(row.get("revision") or 0)
    profile.onboarding = str(row.get("onboarding") or "draft")
    profile.onboarding_reason = str(row.get("onboarding_reason") or "")
    meta = row.get("history_meta")
    if isinstance(meta, str):
        try:
            import json
            meta = json.loads(meta)
        except (TypeError, ValueError):
            meta = {}
    profile.history_meta = meta if isinstance(meta, dict) else {}
    try:
        profile.overrides = store.list_face_config(face_id)
    except Exception:
        profile.overrides = {}
    rt = registry.get(face_id) if face_id in registry.face_ids else None
    if not profile.algorithms:
        profile.algorithms = enabled_algorithms(rt.cfg) if rt is not None else enabled_algorithms(cfg)
    runtime = None
    prediction_ready: dict[str, bool] = {}
    if rt is not None:
        try:
            prediction_ready = _prediction_ready(rt.cfg, rt.db)
        except Exception:
            _warn_throttled(f"{face_id}:detail_ready", "face=%s 读取模型就绪状态失败", face_id)
            prediction_ready = {}
        try:
            db_max = rt.db.max_cut(face_id)
        except Exception:
            _warn_throttled(f"{face_id}:detail_max_cut", "face=%s 读取库内刀数失败", face_id)
            db_max = 0
        state_path = cfg.path(profile.recognizer.state) if profile.recognizer else None
        state = {"path": str(state_path) if state_path else None,
                 "exists": bool(state_path and state_path.is_file())}
        if state_path and state_path.is_file():
            try:
                from yyzj.ingest.recognizer.tracker import load_state
                st, source = load_state(state_path)
                st = st or {}
                state.update({"events": len(st.get("events") or []) + int(st.get("events_trimmed") or 0),
                              "last_minute": st.get("last_minute"),
                              "from_backup": source == "backup"})
            except Exception:
                state["error"] = "state 无法读取"
        runtime = {"face_id": face_id, "db_max_cut": db_max, "state": state}
    missing_algorithms = [alg for alg in (profile.algorithms or enabled_algorithms(cfg))
                          if not prediction_ready.get(alg)]
    ready = profile.onboarding == "ready" and not missing_algorithms
    try:
        face_cfg = rt.cfg if rt is not None else cfg.for_face(face_id)
        recognizer_info = recognition_registry.describe(face_cfg, rt.db if rt is not None else None)
    except Exception:
        recognizer_info = {"recognizer": getattr(profile.recognizer, "id", ""),
                           "title": "", "trainable": False,
                           "source": "missing", "version": None, "ready": False,
                           "warning": "", "face": "", "n_supports": None,
                           "trained_period": None, "path": ""}
    return {
        "profile": payload_of(profile),
        "file": None,
        "revision": int(row.get("revision") or 0),
        "mtime": row.get("updated_at"),
        "loaded": rt is not None,
        "onboarding": profile.onboarding,
        "onboarding_reason": profile.onboarding_reason,
        "ready": ready,
        "missing_algorithms": missing_algorithms,
        "recognizer": recognizer_info,
        "running": bool(opc_tasks and opc_tasks.is_running(face_id)),
        "runtime": runtime,
        "restart_required": ([] if rt is not None
                             and int(rt.revision or 0) == int(row.get("revision") or 0)
                             else ["profile"]),
        "warnings": [],
        "unknown_keys": [],
    }


def parse_xlsx(cfg: Config, raw: bytes, filename: str, target: str = "new",
               db_max_cut: int = 0, numbering: dict | None = None) -> dict:
    """只解析、不落盘、不落库：给上传前的“体检/预览”用。"""
    _table, _info, summary = _decode_upload(
        cfg, raw, filename, target=target, db_max_cut=db_max_cut, numbering=numbering)
    return summary


def import_xlsx(cfg: Config, db, raw: bytes, filename: str, face_id: str, *,
                store=None, numbering: dict | None = None, log=print) -> dict:
    """上传即入库：解析后直接写 cuts，返回体检摘要 + 导入结果。

    历史数据以本地库为唯一真相源，接口不再保留 xlsx 副本；
    重复上传由调用方在入口处拦截（每面只允许导入一次）。
    """
    from yyzj.core.history_import import import_history

    table, info, summary = _decode_upload(
        cfg, raw, filename, target=face_id, db_max_cut=0, numbering=numbering)
    try:
        meta = import_history(cfg, db, table, info, store=store, log=log)
    except ValueError as exc:
        raise ProfileError([{"field": "file", "message": str(exc)}]) from exc
    if store is not None:
        try:
            store.set_history_source(face_id, summary["filename"])
        except Exception:
            pass
    return summary | {"imported": int(len(table)),
                      "approved_cut_count": int(meta.get("approved_cut_count") or 0)}


def _decode_upload(cfg: Config, raw: bytes, filename: str, *, target: str = "new",
                   db_max_cut: int = 0, numbering: dict | None = None
                   ) -> tuple[Any, Any, dict]:
    """校验 → 内存解析 → 摘要。全程不写文件。"""
    from yyzj.core.data import load_history_bytes

    safe = Path(filename or "upload.xlsx").name
    if not safe.lower().endswith(".xlsx"):
        raise ProfileError([{"field": "filename", "message": "只支持 .xlsx 文件"}], status=400)
    if len(raw) > 20 * 1024 * 1024:
        raise ProfileError([{"field": "filename", "message": "文件超过 20 MB"}], status=413)
    profile = cfg.faces.get(target)
    face = profile.face if profile is not None else None
    try:
        table, info, sheet, header_idx = load_history_bytes(
            raw,
            n_supports=None,
            support_spacing_m=(face.support_spacing_m if face is not None else None),
        )
    except ProfileError:
        raise
    except Exception as exc:
        raise ProfileError([{"field": "file", "message": f"xlsx 解析失败：{exc}"}]) from exc
    if len(table) == 0:
        raise ProfileError([{"field": "file", "message": "历史表没有数据行"}])

    last_cut = int(table.cut_no[-1])
    last_dist = round(float(table.distance_m[-1]), 3) if np.isfinite(table.distance_m[-1]) else 0.0
    start_cut = max(int(db_max_cut), last_cut) + 1
    # 已有操作员锚点时，不要用历史末刀把下一刀号拉回去（锚点优先）。
    next_from_anchor = (numbering or {}).get("next_cut_no")
    if next_from_anchor is not None:
        start_cut = max(start_cut, int(next_from_anchor))
    warnings = [f"{i['message']}" for i in info.issues if i.get("level") == "warning"]
    summary = {
        "file": safe,
        "filename": safe,
        "relative_path": safe,
        "sheet": str(sheet),
        "header_row": int(header_idx or 0) + 1,
        "format": info.format,
        "n_supports": int(info.n_supports),
        "cuts": int(info.cut_count),
        "first_cut": int(table.cut_no[0]),
        "last_cut": last_cut,
        "last_distance_m": last_dist,
        "support_spacing_m": info.support_spacing_m,
        "step_m": info.step_m,
        "face_length_m": info.face_length_m,
        "missing_ratio": info.missing_ratio,
        "invalid_ratio": info.invalid_ratio,
        "distance_monotonic": info.distance_monotonic,
        "duplicate_distances": info.duplicate_distances,
        "approved_cut_count": info.approved_cut_count,
        "issues": info.issues,
        "suggested": {"n_supports": int(info.n_supports), "step_m": info.step_m,
                      "support_spacing_m": info.support_spacing_m,
                      "start_cut": start_cut, "base_distance_m": last_dist},
        "warnings": warnings,
    }
    return table, info, summary
