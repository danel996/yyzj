"""pb_hgb 版本包读写：var/models/vNNNN/{hgb_final.joblib, hgb_quantile.joblib, params_hgb.json, meta.json}。

照 bundle.py 的做法先写临时目录再整体改名，避免服务进程读到半成品。meta.json 带
`algorithm: "pb_hgb"`，bundle.available()/strip() 据此判断该版本需要哪些文件。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import joblib

from yyzj.core.pb_hgb_model import HgbBundle, feature_hash, package_info


def save(model: HgbBundle, models_dir: Path, version: str, info: dict, files: dict | None = None) -> Path:
    """files: {目标文件名: 源路径}，一并移入版本目录（如 CDF 图）。"""
    models_dir.mkdir(parents=True, exist_ok=True)
    final = models_dir / version
    tmp = models_dir / f".{version}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    joblib.dump(model.reg, tmp / "hgb_final.joblib", compress=3)
    joblib.dump({0.1: model.q10, 0.9: model.q90}, tmp / "hgb_quantile.joblib", compress=3)
    params = package_info(model)
    (tmp / "params_hgb.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    meta = {"version": version, "algorithm": "pb_hgb", "lags": 0, **info}
    for name, src in (files or {}).items():
        shutil.move(str(src), tmp / name)
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    tmp.rename(final)
    return final


def load(models_dir: Path, version: str) -> tuple[HgbBundle, dict]:
    d = models_dir / version
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    params = json.loads((d / "params_hgb.json").read_text(encoding="utf-8"))
    features = list(params.get("features") or [])
    expected = params.get("feature_hash")
    if expected and feature_hash(features) != expected:
        raise ValueError(f"{version} 的 params_hgb.json 特征指纹不一致，文件可能被改动")
    q = joblib.load(d / "hgb_quantile.joblib")
    model = HgbBundle(
        reg=joblib.load(d / "hgb_final.joblib"),
        q10=q[0.1], q90=q[0.9],
        Q=float(params.get("Q") or 0.0),
        burgers=params["burgers"],
        features=features,
        n_supports=int(params.get("n_supports") or meta.get("n_supports") or 172),
        dwell_min=float(params.get("dwell_min") or 60.0),
        warn=float(params.get("warn") or 0.5),
        horizon_scale=str(params.get("horizon_scale") or "next_cut"),
    )
    return model, meta
