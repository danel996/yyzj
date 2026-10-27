"""模型版本包读写：var/models/vNNNN/{rf.joblib, lstm.keras, meta.json}。

先写入临时目录再整体改名，避免服务进程读到半成品。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import joblib
import numpy as np

from yyzj.core.models import Ensemble, _keras


def save(ens: Ensemble, models_dir: Path, version: str, info: dict, files: dict | None = None) -> Path:
    """files: {目标文件名: 源路径}，一并移入版本目录（如 CDF 图）。"""
    models_dir.mkdir(parents=True, exist_ok=True)
    final = models_dir / version
    tmp = models_dir / f".{version}.tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir()
    joblib.dump(ens.rf, tmp / "rf.joblib", compress=3)
    ens.lstm.save(tmp / "lstm.keras")
    meta = {
        "version": version,
        "lags": ens.lags,
        "means": ens.means.tolist(),
        "mu": ens.mu,
        "sigma": ens.sigma,
        "coef": ens.coef.tolist(),
        "intercept": ens.intercept,
        **info,
    }
    for name, src in (files or {}).items():
        shutil.move(str(src), tmp / name)
    (tmp / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    tmp.rename(final)
    return final


def load(models_dir: Path, version: str) -> tuple[Ensemble, dict]:
    d = models_dir / version
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    ens = Ensemble(
        rf=joblib.load(d / "rf.joblib"),
        lstm=_keras().models.load_model(d / "lstm.keras"),
        lags=int(meta["lags"]),
        means=np.asarray(meta["means"], dtype=float),
        mu=float(meta["mu"]),
        sigma=float(meta["sigma"]),
        coef=np.asarray(meta["coef"], dtype=float),
        intercept=float(meta["intercept"]),
    )
    ens.rf.n_jobs = 1  # 推理时单刀样本少，避免线程池开销
    return ens, meta


def available(models_dir: Path, version: str) -> bool:
    """模型文件是否齐全。清理策略只删权重、保留 meta.json，因此不能只看 meta.json 是否存在。"""
    d = models_dir / version
    return all((d / f).exists() for f in ("rf.joblib", "lstm.keras", "meta.json"))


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
    for name in ("rf.joblib", "lstm.keras", "cdf.png"):
        f = d / name
        if f.exists():
            f.unlink()
            gone = True
    return gone
