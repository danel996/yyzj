"""多步预测误差增长评估（只做离线研究，不进入对外接口）。

在固定留出段（库中最近 holdout_cuts 刀审核通过的数据）上，对每个起点 t 递推出
horizon 1..N 的预测，与以下两条水平线比较：

- 沿用上一刀（persistence）：第 t+h 刀的预测 = 第 t 刀的实测值；
- 支架均值（support mean）：每刀都用训练段各支架均值。

用法：
    python -m algorithms.rf_lstm.horizon_eval [--version v0001] [--holdout 30] [--max-horizon 5] [--csv var/horizon_mae.csv]

结论用于判断接口是否保留 `horizon` 参数（见 README 2.3）：h≥2 若不明显优于基线，
就没有保留的必要——那几步预测用的邻支架/工作面均值都是模型自己编的数。
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import numpy as np

from yyzj.config import Config, load_config
from yyzj.core import data
from yyzj.core.evaluate import metrics
from yyzj.storage.db import APPROVED, Db
from algorithms.rf_lstm import bundle, features as fe


def evaluate(cfg: Config, db: Db, version: str | None = None, holdout: int | None = None,
             max_horizon: int = 5) -> list[dict]:
    face = cfg.face.id
    if version is None:
        active = db.active_version(face)
        if active is None:
            raise RuntimeError("没有 active 模型，请先运行 pixi run bootstrap")
        version = active["version"]
    ens, meta = bundle.load(cfg.models_dir, version)

    cuts = db.all_cuts(face)
    last_ok = max((i for i, c in enumerate(cuts) if c["status"] in APPROVED), default=-1)
    cuts = cuts[:last_ok + 1]
    V, dt, inv = data.matrix_from_cuts(cuts, cfg, training=True)
    T = len(V)
    H = holdout or cfg.train.holdout_cuts
    first = T - H
    if first < ens.lags + fe.FACE_WIN:
        raise RuntimeError(f"数据不足：留出 {H} 刀后训练段只有 {first} 刀")
    means = fe.support_means(V)
    face_mean = np.nanmean(V[:first], axis=0)          # 支架均值基线用训练段统计
    print(f"模型 {version}，第 {cuts[first]['cut_no']}–{cuts[-1]['cut_no']} 刀留出评估 {H} 刀")

    rows = []
    for h in range(1, max_horizon + 1):
        yt, yp, ypers, ymean, n_origin = [], [], [], [], 0
        for t in range(first - 1, T - h):
            hist = V[:t + 1]
            if not np.isfinite(V[t]).any():
                continue
            y = ens.predict_next(hist, dt[:t + 1], horizon=h, inv=inv[:t + 1])
            yt.append(V[t + h])
            yp.append(y[h - 1])
            ypers.append(V[t])                          # 沿用第 t 刀（清洗后）
            ymean.append(face_mean)
            n_origin += 1
        m, mp, mm = (metrics(np.concatenate(yt), np.concatenate(yp)),
                     metrics(np.concatenate(yt), np.concatenate(ypers)),
                     metrics(np.concatenate(yt), np.concatenate(ymean)))
        rows.append({"horizon": h, "origins": n_origin, "mae": m["mae"], "rmse": m["rmse"],
                     "persistence_mae": mp["mae"], "support_mean_mae": mm["mae"]})
        print(f"h={h}  起点 {n_origin}  模型 MAE {m['mae']:.3f}  RMSE {m['rmse']:.3f}  "
              f"沿用上一刀 {mp['mae']:.3f}  支架均值 {mm['mae']:.3f}")
    return rows


def main(argv=None):
    cfg = load_config()
    ap = argparse.ArgumentParser(description="多步预测误差增长评估")
    ap.add_argument("--version", help="模型版本，默认当前 active")
    ap.add_argument("--holdout", type=int, help="留出刀数，默认取 [train].holdout_cuts")
    ap.add_argument("--max-horizon", type=int, default=5)
    ap.add_argument("--csv", help="把结果写入 CSV")
    args = ap.parse_args(argv)
    db = Db(cfg.db_path)
    rows = evaluate(cfg, db, args.version, args.holdout, args.max_horizon)
    if args.csv:
        path = Path(args.csv)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"已写入 {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
