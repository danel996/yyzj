"""识别器插件扫描与加载。

扫描顶层 `recognizers/*/plugin.py`；某个目录导入失败只记告警并跳过，
不影响其他识别器。结果带缓存，替换目录后调用 `rescan()` 或重启 serve 生效。
"""
from __future__ import annotations

import importlib
import logging
import threading
from pathlib import Path

from yyzj.core.recognizer_spec import (MODEL_FILE, RECOGNIZER_ID_RE,
                                       RecognizerSpec)

log = logging.getLogger("yyzj.recognizer.plugins")

ROOT = Path(__file__).resolve().parents[3]
RECOGNIZERS_DIR = ROOT / "recognizers"
PACKAGE = "recognizers"
# 旧配置/旧工作面没有 recognizer.id 时使用的现场默认识别器
DEFAULT_ID = "40108-20261108"

_lock = threading.Lock()
_cache: dict[str, RecognizerSpec] | None = None
_errors: dict[str, str] = {}


class UnknownRecognizer(LookupError):
    """工作面引用的识别器目录不存在或导入失败。"""


class NotTrainable(RuntimeError):
    """该识别器不支持按面训练。"""


def recognizer_dir(rec_id: str) -> Path:
    return RECOGNIZERS_DIR / str(rec_id)


def _load_one(path: Path) -> RecognizerSpec:
    rec_id = path.name
    module = importlib.import_module(f"{PACKAGE}.{rec_id}.plugin")
    raw = getattr(module, "SPEC", None)
    if not isinstance(raw, dict) or not raw.get("title"):
        raise ValueError("plugin.SPEC 必须是带 title 的 dict")
    if not callable(getattr(module, "create_service", None)):
        raise ValueError("plugin 缺少 create_service")
    trainable = (path / "train.py").is_file()
    if raw.get("trainable") is not None and bool(raw["trainable"]) != trainable:
        raise ValueError("plugin.SPEC.trainable 与目录内 train.py 是否存在不一致")
    return RecognizerSpec(
        id=rec_id, package=f"{PACKAGE}.{rec_id}", title=str(raw["title"]),
        description=str(raw.get("description") or ""),
        has_model=(path / MODEL_FILE).is_file(), trainable=trainable)


def rescan() -> dict[str, RecognizerSpec]:
    global _cache
    found: dict[str, RecognizerSpec] = {}
    errors: dict[str, str] = {}
    if RECOGNIZERS_DIR.is_dir():
        for child in sorted(RECOGNIZERS_DIR.iterdir()):
            if not child.is_dir() or child.name.startswith((".", "_")):
                continue
            if not (child / "plugin.py").is_file():
                continue
            if not RECOGNIZER_ID_RE.match(child.name):
                errors[child.name] = "目录名不是合法的识别器 ID"
                log.warning("跳过识别器目录 %s：目录名不合法", child.name)
                continue
            try:
                found[child.name] = _load_one(child)
            except Exception as exc:  # 单个识别器坏了不能拖垮其他识别器
                errors[child.name] = f"{type(exc).__name__}: {exc}"
                log.warning("识别器 %s 加载失败，已跳过：%s", child.name, exc)
    with _lock:
        _cache = found
        _errors.clear()
        _errors.update(errors)
    return found


def scan() -> dict[str, RecognizerSpec]:
    with _lock:
        cached = _cache
    return cached if cached is not None else rescan()


def ids() -> list[str]:
    return list(scan())


def load_errors() -> dict[str, str]:
    scan()
    return dict(_errors)


def get(rec_id: str | None) -> RecognizerSpec:
    key = str(rec_id or DEFAULT_ID)
    specs = scan()
    if key not in specs:
        reason = _errors.get(key)
        hint = f"（{reason}）" if reason else ""
        raise UnknownRecognizer(
            f"识别器 {key} 不存在或加载失败{hint}；可用识别器：{', '.join(specs) or '无'}")
    return specs[key]


def of_cfg(cfg) -> RecognizerSpec:
    """cfg.recognizer.id 对应的识别器；旧配置缺省按 DEFAULT_ID。"""
    rec = getattr(cfg, "recognizer", None)
    return get(getattr(rec, "id", None) or DEFAULT_ID)


def trainer(spec_or_id) -> object:
    """返回识别器的 train 模块；不可训练的识别器抛 NotTrainable。"""
    spec = spec_or_id if isinstance(spec_or_id, RecognizerSpec) else get(spec_or_id)
    if not spec.trainable:
        raise NotTrainable(f"识别器 {spec.id}（{spec.title}）不需要识别模型训练")
    return spec.load_module("train")


def listing() -> list[dict]:
    return [spec.public() for spec in scan().values()]
