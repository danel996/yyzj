"""RF_LSTM 版本包读写：var/faces/<id>/models/vNNNN/{rf.joblib, lstm.keras, meta.json}。

先写入临时目录再整体改名，避免服务进程读到半成品。跨算法的可用性判断与清理见
`yyzj/core/bundle.py`（按 meta.json 的 algorithm 取必需文件）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import joblib
import numpy as np

from algorithms.rf_lstm.models import Ensemble, _keras
from yyzj.core.bundle import replace_dir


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
        "algorithm": "RF_LSTM",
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
    return replace_dir(tmp, final)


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
