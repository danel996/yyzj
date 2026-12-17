"""PB_HGB 版本包读写：var/faces/<id>/models/vNNNN/{hgb.joblib, low.joblib, high.joblib, meta.json}。

先写入临时目录再整体改名，避免服务进程读到半成品。跨算法的可用性判断与清理见
`yyzj/core/bundle.py`（按 meta.json 的 algorithm 取必需文件）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import joblib
import numpy as np

from algorithms.pb_hgb.models import HgbBundle
from yyzj.core.bundle import replace_dir


def save(bundle: HgbBundle, models_dir: Path, version: str, info: dict,
         files: dict | None = None) -> Path:
    """files: {目标文件名: 源路径}，一并移入版本目录（如 CDF 图）。"""
    models_dir.mkdir(parents=True, exist_ok=True)
    final = models_dir / version
    tmp = models_dir / f".{version}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    joblib.dump(bundle.reg, tmp / "hgb.joblib", compress=3)
    joblib.dump(bundle.low, tmp / "low.joblib", compress=3)
    joblib.dump(bundle.high, tmp / "high.joblib", compress=3)
    meta = {
        "version": version,
        "algorithm": "PB_HGB",
        "lags": int(bundle.lags),
        "means": np.asarray(bundle.means, dtype=float).tolist(),
        "half_life": float(bundle.half_life),
        "low_q": float(bundle.low_q),
        "high_q": float(bundle.high_q),
        "q": float(bundle.q),
        "n_features": int(bundle.n_features),
        **(info or {}),
    }
    for name, src in (files or {}).items():
        shutil.move(str(src), tmp / name)
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    return replace_dir(tmp, final)


def load(models_dir: Path, version: str) -> tuple[HgbBundle, dict]:
    d = models_dir / version
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    bundle = HgbBundle(
        reg=joblib.load(d / "hgb.joblib"),
        low=joblib.load(d / "low.joblib"),
        high=joblib.load(d / "high.joblib"),
        q=float(meta.get("q") or 0.0),
        lags=int(meta["lags"]),
        means=np.asarray(meta["means"], dtype=float),
        half_life=float(meta.get("half_life") or 22.0),
        low_q=float(meta.get("low_q") or 0.1),
        high_q=float(meta.get("high_q") or 0.9),
        n_features=int(meta.get("n_features") or 0),
    )
    return bundle, meta
