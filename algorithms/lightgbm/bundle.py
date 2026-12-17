"""LightGBM 版本包读写：point.joblib / low.joblib / high.joblib / meta.json。"""
from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import joblib

from yyzj.core.bundle import replace_dir


@dataclass
class LightGbmBundle:
    point: object
    low: object
    high: object
    q: float
    feature_cols: list[str]
    support_spacing: float
    valid_min: float
    lag_steps: int = 30
    roll_windows: list[int] | None = None


def save(bundle: LightGbmBundle, models_dir: Path, version: str, info: dict,
         files: dict | None = None) -> Path:
    models_dir.mkdir(parents=True, exist_ok=True)
    final = models_dir / version
    tmp = models_dir / f".{version}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    joblib.dump(bundle.point, tmp / "point.joblib", compress=3)
    joblib.dump(bundle.low, tmp / "low.joblib", compress=3)
    joblib.dump(bundle.high, tmp / "high.joblib", compress=3)
    meta = {
        "version": version,
        "algorithm": "LightGBM",
        "q": float(bundle.q),
        "feature_cols": list(bundle.feature_cols),
        "support_spacing": float(bundle.support_spacing),
        "support_spacing_m": float(bundle.support_spacing),
        "valid_min": float(bundle.valid_min),
        "lag_steps": int(bundle.lag_steps),
        "roll_windows": list(bundle.roll_windows or []),
        **(info or {}),
    }
    for name, src in (files or {}).items():
        shutil.move(str(src), tmp / name)
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    return replace_dir(tmp, final)


def load(models_dir: Path, version: str) -> tuple[LightGbmBundle, dict]:
    d = models_dir / version
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    bundle = LightGbmBundle(
        point=joblib.load(d / "point.joblib"),
        low=joblib.load(d / "low.joblib"),
        high=joblib.load(d / "high.joblib"),
        q=float(meta.get("q") or 0.0),
        feature_cols=list(meta["feature_cols"]),
        support_spacing=float(meta.get("support_spacing_m") or meta.get("support_spacing") or 1.75),
        valid_min=float(meta.get("valid_min") or 10.0),
        lag_steps=int(meta.get("lag_steps") or 30),
        roll_windows=list(meta.get("roll_windows") or [5, 10, 20, 50]),
    )
    return bundle, meta
