"""识别模型解析：面启用版本 → 识别器自带的内置模型。

识别模型与预测模型分开存放：
- 内置模型：``recognizers/<识别器ID>/model.joblib`` + ``meta.json``，随识别器目录发布；
- 按面版本：``var/faces/<face>/models/recognizer/<识别器ID>/vNNNN/``，由 trainer 训练生成。
  版本目录按识别器 ID 分开，切换识别器不会误加载别的识别器训练出的模型。

``resolve_model`` 是唯一入口，OPC 采集循环、工作面列表和训练回放都走这里，
避免各处自己拼模型路径。没有模型的识别器（如逐刀快照）返回 ``(None, {}, "none")``。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path

from yyzj.core.recognizer_spec import META_FILE, MODEL_FILE
from yyzj.ingest.recognizer import plugins

log = logging.getLogger("yyzj.recognizer.registry")

# 默认（内置）识别器的 ID；旧工作面没有 recognizer.id 时使用它
BUILTIN_ID = plugins.DEFAULT_ID
BUILTIN_FACE = "40108"
# 面版本的子目录名；预测模型的版本扫描/清理必须跳过它
RECOGNIZER_SUBDIR = "recognizer"
VERSION_MODEL_NAME = MODEL_FILE
VERSION_META_NAME = META_FILE
_VERSION_RE = re.compile(r"^v\d+$")

# settings 表里保存当前启用的按面识别模型版本；空表示使用内置模型。
# 默认识别器沿用旧键，其他识别器的键带识别器 ID 后缀。
ACTIVE_KEY = "recognizer_active"
_fallback_warned: set[tuple[str, str]] = set()
_migrated: set[str] = set()


def recognizer_id(cfg) -> str:
    rec = getattr(cfg, "recognizer", None)
    return str(getattr(rec, "id", None) or BUILTIN_ID)


def active_key(rec_id: str | None = None) -> str:
    rec_id = str(rec_id or BUILTIN_ID)
    return ACTIVE_KEY if rec_id == BUILTIN_ID else f"{ACTIVE_KEY}:{rec_id}"


def builtin_dir(rec_id: str | None = None) -> Path:
    return plugins.recognizer_dir(rec_id or BUILTIN_ID)


def builtin_model_path(rec_id: str | None = None) -> Path:
    return builtin_dir(rec_id) / MODEL_FILE


def builtin_contract_path(rec_id: str | None = None) -> Path:
    return builtin_dir(rec_id) / META_FILE


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def builtin_meta(rec_id: str | None = None) -> dict:
    """内置模型的元数据；文件缺失时仍返回可判定的默认值。"""
    rec_id = rec_id or BUILTIN_ID
    meta = _read_json(builtin_contract_path(rec_id))
    if rec_id == BUILTIN_ID:
        meta.setdefault("face", BUILTIN_FACE)
        meta.setdefault("n_supports", 221)
    meta.setdefault("recognizer", rec_id)
    meta.setdefault("source", "交付")
    return meta


def check_meta_owner(meta: dict, rec_id: str, where: str = "") -> None:
    """模型 meta 写明了所属识别器时必须与当前识别器一致，防止别的识别器的模型被误加载。"""
    owner = meta.get("recognizer")
    if owner and str(owner) != str(rec_id):
        raise ValueError(f"{where or '识别模型'}属于识别器 {owner}，当前面使用 {rec_id}，拒绝加载")


def _migrate_legacy(cfg) -> None:
    """一次性把旧布局 models/recognizer/vNNNN 迁到 models/recognizer/<内置识别器>/vNNNN。"""
    root = Path(cfg.models_dir) / RECOGNIZER_SUBDIR
    key = str(root)
    if key in _migrated:
        return
    _migrated.add(key)
    if not root.is_dir():
        return
    target = root / BUILTIN_ID
    for child in sorted(root.iterdir()):
        if not (child.is_dir() and _VERSION_RE.match(child.name)):
            continue
        target.mkdir(parents=True, exist_ok=True)
        dest = target / child.name
        if dest.exists():
            continue
        shutil.move(str(child), str(dest))
        meta_path = dest / META_FILE
        meta = _read_json(meta_path)
        if meta and "recognizer" not in meta:
            meta["recognizer"] = BUILTIN_ID
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
        log.info("识别模型版本 %s 已迁到 %s", child.name, target)


def versions_dir(cfg) -> Path:
    _migrate_legacy(cfg)
    return Path(cfg.models_dir) / RECOGNIZER_SUBDIR / recognizer_id(cfg)


def version_dir(cfg, version: str) -> Path:
    return versions_dir(cfg) / str(version)


def version_files(cfg, version: str) -> tuple[Path, Path]:
    d = version_dir(cfg, version)
    return d / VERSION_MODEL_NAME, d / VERSION_META_NAME


def version_complete(cfg, version: str) -> bool:
    model, meta = version_files(cfg, version)
    return model.is_file() and meta.is_file()


def version_meta(cfg, version: str) -> dict:
    _, meta_path = version_files(cfg, version)
    return _read_json(meta_path)


def list_versions(cfg) -> list[dict]:
    """面内识别模型版本，按版本号倒序；只返回带 meta.json 的目录。"""
    root = versions_dir(cfg)
    if not root.is_dir():
        return []
    out = []
    for child in root.iterdir():
        if not child.is_dir():
            continue
        meta = _read_json(child / VERSION_META_NAME)
        if not meta:
            continue
        out.append({
            "version": child.name,
            "meta": meta,
            "ready": (child / VERSION_MODEL_NAME).is_file(),
            "path": str(child),
        })
    out.sort(key=lambda item: item["version"], reverse=True)
    return out


def active_version(db, rec_id: str | None = None) -> str | None:
    if db is None:
        return None
    key = active_key(rec_id)
    try:
        value = db.get_settings({key: None}).get(key)
    except Exception:
        return None
    return str(value) if value else None


def set_active_version(db, rec_id: str | None, version: str | None) -> None:
    db.put_settings({active_key(rec_id): version or None})


def resolve_model(cfg, db=None) -> tuple[Path | None, dict, str]:
    """返回 (模型文件, 元数据, 来源)；来源为 ``face`` / ``builtin`` / ``none``。

    面版本记录在库而文件在工作区：只有文件完整时才使用；否则回落到识别器内置模型
    并记录告警，避免模型被清理后整个面停止识别。识别器没有内置模型时来源为 ``none``。
    """
    rec_id = recognizer_id(cfg)
    spec = plugins.get(rec_id)
    version = active_version(db, rec_id) if spec.trainable else None
    if version:
        model_path, _ = version_files(cfg, version)
        if version_complete(cfg, version):
            meta = version_meta(cfg, version)
            check_meta_owner(meta, rec_id, f"面识别模型 {version}")
            meta.setdefault("face", getattr(cfg.face, "id", ""))
            meta.setdefault("n_supports", int(cfg.face.n_supports))
            return model_path, meta, "face"
        log_key = (str(getattr(cfg.face, "id", "-")), str(version))
        if log_key not in _fallback_warned:
            _fallback_warned.add(log_key)
            log.warning("face=%s 启用的识别模型 %s 文件不完整，回落到识别器 %s 的内置模型",
                        getattr(cfg.face, "id", "-"), version, rec_id)
    if not spec.has_model:
        return None, {"recognizer": rec_id}, "none"
    meta = builtin_meta(rec_id)
    check_meta_owner(meta, rec_id, "内置识别模型")
    return builtin_model_path(rec_id), meta, "builtin"


def support_warning(cfg, meta: dict) -> str:
    """识别模型训练支架数与本面不一致时的提示；一致时返回空串。"""
    trained = meta.get("n_supports")
    try:
        trained_n = int(trained) if trained is not None else 0
    except (TypeError, ValueError):
        trained_n = 0
    current = int(getattr(cfg.face, "n_supports", 0) or 0)
    if not trained_n or not current or trained_n == current:
        return ""
    face = str(meta.get("face") or BUILTIN_FACE)
    return (f"识别模型按 {face}（{trained_n} 架）训练，本面 {current} 架，"
            "识别精度未验证")


def describe(cfg, db=None) -> dict:
    """接口/日志用的识别器与识别模型概况。"""
    rec_id = recognizer_id(cfg)
    try:
        spec = plugins.get(rec_id)
    except plugins.UnknownRecognizer as exc:
        return {"recognizer": rec_id, "title": "", "trainable": False, "source": "missing",
                "version": None, "path": "", "face": "", "n_supports": None,
                "trained_period": None, "warning": str(exc), "ready": False}
    path, meta, source = resolve_model(cfg, db)
    version = active_version(db, rec_id) if source == "face" else None
    return {
        "recognizer": rec_id,
        "title": spec.title,
        "trainable": spec.trainable,
        "source": source,
        "version": version,
        "path": str(path) if path else "",
        "face": str(meta.get("face") or ""),
        "n_supports": meta.get("n_supports"),
        "trained_period": meta.get("trained_period"),
        "warning": support_warning(cfg, meta) if source != "none" else "",
        "ready": bool(path and Path(path).is_file()) if source != "none" else True,
    }
