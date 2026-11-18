"""模型版本包的跨算法工具：可用性判断、元数据校验、清理与算法识别。

一个版本目录 `var/faces/<id>/models/vNNNN/` 由哪个算法创建，写在 `meta.json` 的
`algorithm` 字段里；旧版本没有该字段时按 `RF_LSTM` 兜底。版本文件清单来自
`yyzj.core.algorithm_spec`，PINN 按 `meta["members"]` 动态生成。
"""
from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path

from yyzj.core.algorithm_spec import ALGORITHM_SPECS
from yyzj.core.recognizer_contract import (RECOGNIZER_BINS_WINDOW,
                                           RECOGNIZER_WARMUP_BINS)

log = logging.getLogger("yyzj.bundle")

# 特征口径版本；模型结构/特征列发生不兼容变化时递增，加载时强校验
FEATURE_VERSION = 1

REQUIRED_FILES = {name: spec.required_files for name, spec in ALGORITHM_SPECS.items()}
STRIP_FILES = {name: spec.strip_files for name, spec in ALGORITHM_SPECS.items()}
# 识别模型版本放在 models/recognizer/ 下，预测模型的版本扫描/清理必须跳过。
RESERVED_VERSION_DIRS = {"recognizer"}


def version_dir(models_dir: Path, version: str) -> Path | None:
    """预测模型版本目录；保留目录或非法版本名返回 None，避免误删识别模型。"""
    name = str(version or "")
    if not name or name in RESERVED_VERSION_DIRS or name in (".", ".."):
        return None
    if "/" in name or "\\" in name:
        return None
    return Path(models_dir) / name


def _meta(models_dir: Path, version: str) -> dict:
    d = version_dir(models_dir, version)
    if d is None:
        return {}
    try:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def algorithm_of(models_dir: Path, version: str) -> str:
    """读 meta.json 的 algorithm；旧版本没有该字段或写的是 rf_lstm 时归一化为 RF_LSTM。"""
    name = _meta(models_dir, version).get("algorithm") or "RF_LSTM"
    return "RF_LSTM" if name == "rf_lstm" else name


def required_files(models_dir: Path, version: str) -> tuple[str, ...]:
    """按算法返回必需文件；PINN 的成员数来自 meta.json。"""
    alg = algorithm_of(models_dir, version)
    if alg == "PINN":
        meta = _meta(models_dir, version)
        members = int(meta.get("members") or 3)
        return tuple(f"member_{i}.pt" for i in range(members)) + ("scaler.joblib", "meta.json")
    return REQUIRED_FILES.get(alg, REQUIRED_FILES["RF_LSTM"])


def available(models_dir: Path, version: str) -> bool:
    """模型文件是否齐全。清理策略只删权重、保留 meta.json，因此不能只看 meta.json 是否存在。"""
    d = version_dir(models_dir, version)
    if d is None:
        return False
    return all((d / f).exists() for f in required_files(models_dir, version))


def remove(models_dir: Path, version: str) -> None:
    d = version_dir(models_dir, version)
    if d is not None and d.exists():
        shutil.rmtree(d)


def strip(models_dir: Path, version: str) -> bool:
    """只删权重与图，保留 meta.json 与目录（版本记录仍可在大屏上查看）。返回是否删除了文件。"""
    d = version_dir(models_dir, version)
    if d is None or not d.exists():
        return False
    alg = algorithm_of(models_dir, version)
    files = STRIP_FILES.get(alg, STRIP_FILES["RF_LSTM"])
    if alg == "PINN":
        meta = _meta(models_dir, version)
        members = int(meta.get("members") or 3)
        files = tuple(f"member_{i}.pt" for i in range(members)) + ("scaler.joblib", "cdf.png")
    gone = False
    for name in files:
        f = d / name
        if f.exists():
            f.unlink()
            gone = True
    return gone


def _num(meta: dict, *names: str) -> float | None:
    for name in names:
        value = meta.get(name)
        if value is not None:
            try:
                return float(value)
            except (TypeError, ValueError):
                return None
    return None


def _close(actual: float | None, expected: float | None, *, rel: float, abs_: float) -> bool:
    if actual is None or expected is None:
        return True
    return abs(actual - expected) <= max(float(abs_), abs(float(expected)) * float(rel))


def validate(models_dir: Path, version: str, cfg, algorithm: str) -> tuple[bool, str]:
    """加载前校验模型与当前工作面/代码是否匹配；返回 (ok, reason)。"""
    if version_dir(models_dir, version) is None:
        return False, f"非法模型版本号：{version}"
    if not available(models_dir, version):
        return False, f"模型文件缺失：{version}（需重新训练该算法）"
    meta = _meta(models_dir, version)
    if not meta:
        return False, f"模型缺少 meta.json：{version}"

    meta_alg = meta.get("algorithm") or "RF_LSTM"
    if meta_alg == "rf_lstm":
        meta_alg = "RF_LSTM"
    if algorithm and meta_alg != algorithm:
        return False, f"模型算法为 {meta_alg}，与请求的 {algorithm} 不一致"

    face_id = str(meta.get("face_id") or "")
    if not face_id:
        return False, "模型缺少 face_id，需要重新训练"
    if face_id != str(cfg.face.id):
        return False, f"模型属于工作面 {face_id}，与当前面 {cfg.face.id} 不一致"

    n_supports = meta.get("n_supports")
    if n_supports is None:
        return False, "模型缺少 n_supports，需要重新训练"
    if int(n_supports) != int(cfg.face.n_supports):
        return False, f"模型支架数 {n_supports}，与当前面 {cfg.face.n_supports} 不一致"

    spacing = _num(meta, "support_spacing_m", "support_spacing", "grid_length")
    expected_spacing = cfg.face.support_spacing_m
    if expected_spacing is not None and spacing is not None and not _close(
            spacing, float(expected_spacing), rel=0.02, abs_=0.02):
        return False, f"模型支架间距 {spacing:g}，与当前面 {float(expected_spacing):g} 不一致"

    step = _num(meta, "advance_step_m", "grid_distance")
    if step is not None and not _close(step, float(cfg.face.step_m), rel=0.05, abs_=0.05):
        return False, f"模型推进步距 {step:g}，与当前面 {float(cfg.face.step_m):g} 不一致"

    feature_version = meta.get("feature_version")
    if feature_version is None:
        return False, "模型特征版本缺失，需要重新训练"
    if int(feature_version) != FEATURE_VERSION:
        return False, "模型特征版本过期，需要重新训练"

    # 切刀生成口径：模型只记录它训练时实际使用的判断周期/压力口径/窗口。
    # 旧模型没有这些键时保持兼容；新模型必须与当前面一致，避免 5 分钟模型
    # 在 10 分钟判断周期下被静默加载。
    recognizer = getattr(cfg, "recognizer", None)
    if recognizer is not None:
        contract = {
            "decision_minutes": float(getattr(recognizer, "decision_minutes", 5)),
            "pressure_min": float(getattr(recognizer, "pressure_min", 0.0)),
            "pressure_max": float(getattr(recognizer, "pressure_max", 85.0)),
            "fill_value": float(getattr(recognizer, "fill_value", 30.0)),
        }
        for key, expected in contract.items():
            if key not in meta:
                continue
            actual = _num(meta, key)
            if actual is None:
                return False, f"模型 {key} 非法，需要重新训练"
            if abs(actual - expected) > 1e-9:
                return False, (f"模型 {key}={actual:g}，与当前面 {expected:g} 不一致；"
                               "切刀生成口径已变化，需要重新训练")
        for key, expected in (("warmup_bins", RECOGNIZER_WARMUP_BINS),
                              ("bins_window", RECOGNIZER_BINS_WINDOW)):
            if key not in meta:
                continue
            try:
                actual_int = int(meta[key])
            except (TypeError, ValueError):
                log.warning("模型 %s 的 %s 非法：%r，按当前内核 %s 继续加载",
                            version, key, meta[key], expected)
                continue
            if actual_int != int(expected):
                # 这两个值只影响可用历史长度/起判时间，不改变最近窗口的特征值；
                # 记录告警即可，不因为旧模型窗口不同就拒绝加载。
                log.warning("模型 %s 的 %s=%d 与当前内核 %d 不一致，按当前内核继续加载",
                            version, key, actual_int, expected)
    return True, ""
