"""PB_HGB 独立运行脚本。

直接在本目录运行：
    python main.py             # 用 datas/40109 历史宽表训练并评估
    python main.py --fast      # 小轮数快速跑通
    python main.py --demo      # 只用合成数据检查特征链路

脚本会自动把仓库根加入 import 路径，因此不需要安装主服务。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd

from algorithms.pb_hgb import features as fe
from algorithms.pb_hgb import models
from yyzj.config import load_config
from yyzj.core import data, evaluate

# 与 RF_LSTM/LightGBM/PINN 使用同一份 40109 长表
DEFAULT_DATA = ROOT / "datas" / "40109总推进距离矿压数据集.xlsx"


def _demo() -> None:
    rng = np.random.default_rng(42)
    V = 30.0 + rng.normal(0, 2, size=(60, 8))
    V[3, 2] = np.nan
    dt = np.full(len(V), 1.25)
    means = fe.support_means(V)
    P = fe.prepare(V, dt, means)
    idx = fe.valid_inputs(len(V), 5)
    print("demo: base", P.base.shape, "tabular", fe.tabular(P, idx, 5).shape,
          "features", fe.n_tabular(5))
    print("demo ok")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PB_HGB（物理基线+HGB修正模型）独立训练/评估脚本")
    ap.add_argument("--data", default=str(DEFAULT_DATA), help="历史数据路径；默认 datas/40109 长表")
    ap.add_argument("--fast", action="store_true", help="减少 HGB 迭代轮数，快速跑通")
    ap.add_argument("--demo", action="store_true", help="只用合成数据检查特征链路")
    args = ap.parse_args(argv)
    if args.demo:
        _demo()
        return 0

    cfg = load_config()
    if args.fast:
        cfg.pb_hgb.hgb_max_iter = 30
        cfg.train.lags = 3

    path = Path(args.data)
    if not path.is_absolute():
        path = ROOT / path
    frame = pd.read_excel(path)
    long_cols = {"工作面距离/m", "工作面长度/m", "顶板压力/Mpa"}
    if long_cols.issubset(frame.columns):
        # 长表：与 LightGBM/PINN 使用同一份文件；长表没有进刀时间，dt 取历史中位数 1.25 h
        piv = frame.pivot_table(index="工作面距离/m", columns="工作面长度/m",
                                values="顶板压力/Mpa", aggfunc="mean")
        piv = piv.sort_index().sort_index(axis=1)
        raw = piv.to_numpy(dtype=float)
        V = data.clean(raw, cfg)
        inv = data.invalid_mask(raw, cfg)
        dt = np.full(len(V), 1.25, dtype=float)
    else:
        # 兼容直接传入旧宽表
        cfg.face.history_xlsx = str(path)
        tb = data.load_history(cfg)
        V = data.clean(tb.values, cfg)
        inv = data.invalid_mask(tb.values, cfg)
        dt = data.interval_hours(tb.cut_time)
    split = int(len(V) * (1 - cfg.train.bootstrap_holdout_ratio))
    print(f"历史 {len(V)} 刀，训练 {split} 刀，评估 {len(V) - split} 刀")

    bundle = models.train_bundle(V[:split], dt[:split], cfg, inv=inv[:split])
    yt, yp, pers = models.evaluate_on(bundle, V, dt, split, inv=inv)
    m = evaluate.metrics(yt, yp)
    b = evaluate.metrics(yt, pers)
    print(f"测试集 MAE {m['mae']:.3f}（沿用上一刀 {b['mae']:.3f}），"
          f"RMSE {m['rmse']:.3f}，相对误差<10% {m['p10']:.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
