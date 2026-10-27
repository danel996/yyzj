"""评估指标与 CDF 图。"""
from __future__ import annotations

from pathlib import Path

import numpy as np


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    ok = np.isfinite(y_true) & np.isfinite(y_pred)
    if not ok.any():
        return {"n": 0, "mae": None, "rmse": None, "p10": None, "p20": None}
    err = y_pred[ok] - y_true[ok]
    rel = np.abs(err) / np.maximum(np.abs(y_true[ok]), 1e-6) * 100
    return {
        "n": int(ok.sum()),
        "mae": float(np.mean(np.abs(err))),
        "rmse": float(np.sqrt(np.mean(err ** 2))),
        "p10": float(np.mean(rel < 10) * 100),
        "p20": float(np.mean(rel < 20) * 100),
    }


def save_cdf(y_true: np.ndarray, y_pred: np.ndarray, path: Path, title: str) -> None:
    """相对误差累计分布图（沿用原脚本样式）。"""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams["font.sans-serif"] = ["SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    y_true = np.asarray(y_true, dtype=float)
    y_pred = np.asarray(y_pred, dtype=float)
    ok = np.isfinite(y_true) & np.isfinite(y_pred)
    if not ok.any():
        return
    rel = np.sort(np.abs(y_pred[ok] - y_true[ok]) / np.maximum(np.abs(y_true[ok]), 1e-6) * 100)
    cdf = np.arange(1, len(rel) + 1) / len(rel)
    m = metrics(y_true, y_pred)

    fig = plt.figure(figsize=(9, 6), dpi=150)
    plt.fill_betweenx(cdf, 0, 10, color="#4CAF50", alpha=0.35, label="<10%")
    plt.fill_betweenx(cdf, 10, 20, color="#81C784", alpha=0.35, label="10–20%")
    plt.fill_betweenx(cdf, 20, 30, color="#FFF176", alpha=0.35, label="20–30%")
    plt.plot(rel, cdf, "k", linewidth=2.5)
    for x in (10, 20, 30):
        plt.axvline(x, linestyle="--", color="gray")
    plt.text(70, 0.25,
             f"<10%: {m['p10']:.2f}%\n<20%: {m['p20']:.2f}%\n<30%: {np.mean(rel < 30) * 100:.2f}%\n\n"
             f"MAE={m['mae']:.3f} MPa\nRMSE={m['rmse']:.3f} MPa",
             bbox=dict(facecolor="white", edgecolor="black"))
    plt.xlabel("Relative Error (%)")
    plt.ylabel("Cumulative Probability")
    plt.title(title)
    plt.xlim(0, 100)
    plt.ylim(0, 1.02)
    plt.grid(True, linestyle="--", alpha=0.4)
    plt.legend()
    plt.tight_layout()
    fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
