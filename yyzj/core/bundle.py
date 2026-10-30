"""模型版本包的跨算法工具：可用性判断、清理与算法识别。

一个版本目录 `var/models/vNNNN/` 由哪个算法创建，写在 `meta.json` 的 `algorithm` 字段里；
旧版本（algorithm 维度上线前）没有该字段，统一按 `rf_lstm` 兜底。

各算法的权重读写在本算法的包里：
    rf_lstm/bundle.py   save() / load()
    yyzj/core/bundle_hgb.py   save() / load()
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

# 每个算法上线所需的文件；strip() 清理时删除的权重与图
REQUIRED_FILES = {
    "rf_lstm": ("rf.joblib", "lstm.keras", "meta.json"),
    "pb_hgb": ("hgb_final.joblib", "hgb_quantile.joblib", "params_hgb.json", "meta.json"),
}
STRIP_FILES = {
    "rf_lstm": ("rf.joblib", "lstm.keras", "cdf.png"),
    "pb_hgb": ("hgb_final.joblib", "hgb_quantile.joblib", "cdf.png"),
}


def algorithm_of(models_dir: Path, version: str) -> str:
    """读 meta.json 的 algorithm；已有历史版本没有该字段，统一按 rf_lstm 兜底。"""
    d = models_dir / version
    try:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        return meta.get("algorithm") or "rf_lstm"
    except (OSError, ValueError):
        return "rf_lstm"


def available(models_dir: Path, version: str) -> bool:
    """模型文件是否齐全。清理策略只删权重、保留 meta.json，因此不能只看 meta.json 是否存在。

    必需文件按 meta.json 的 algorithm 决定（旧版本没有该字段时按 rf_lstm 处理）。
    """
    d = models_dir / version
    required = REQUIRED_FILES.get(algorithm_of(models_dir, version), REQUIRED_FILES["rf_lstm"])
    return all((d / f).exists() for f in required)


def remove(models_dir: Path, version: str) -> None:
    d = models_dir / version
    if d.exists():
        shutil.rmtree(d)


def strip(models_dir: Path, version: str) -> bool:
    """只删权重与图，保留 meta.json 与目录（版本记录仍可在大屏上查看）。返回是否删除了文件。"""
    d = models_dir / version
    if not d.exists():
        return False
    gone = False
    for name in STRIP_FILES.get(algorithm_of(models_dir, version), STRIP_FILES["rf_lstm"]):
        f = d / name
        if f.exists():
            f.unlink()
            gone = True
    return gone
