# -*- coding: utf-8 -*-
"""
pb_hgb 算法演示：读取监测系统导出的 5 分钟 Excel，跑两个实验。

    python scripts/pb_hgb_demo.py <Excel 所在文件夹> [--out <输出目录>]

文件夹里放“压力数据*.xlsx”和“左后压力数据*.xlsx”，例如 40109 工作面的 12 个文件。
默认输出写到当前目录（前方压力水平预测.csv、5分钟压力预测.csv）。
"""
from __future__ import annotations

import argparse
import glob
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pb_hgb import zhijia_5min as z5  # noqa: E402
from pb_hgb import zhijia_forecast as zf  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="pb_hgb 算法演示（实验一 / 实验二）")
    ap.add_argument("folder", help="Excel 所在文件夹")
    ap.add_argument("--out", default=".", help="CSV 输出目录（默认当前目录）")
    args = ap.parse_args(argv)

    folder = Path(args.folder)
    files_A = sorted(glob.glob(str(folder / "压力数据*.xlsx")))
    files_B = sorted(glob.glob(str(folder / "左后压力数据*.xlsx")))
    if not files_A or not files_B:
        sys.exit(f"在 {folder} 里没找到“压力数据*.xlsx”和“左后压力数据*.xlsx”")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    times, A, B = zf.load_excel(files_A, files_B)          # A、B：时刻数 × 支架数
    print(f"读入 {len(times)} 个时刻、{A.shape[1]} 台支架：{times[0]} 至 {times[-1]}")

    print("\n【实验二】前方压力水平（按推进距离）")
    table, info = zf.forecast_ahead(A, B)
    print(info)
    print(table.head(5).to_string(index=False))
    table.to_csv(out / "前方压力水平预测.csv", index=False, encoding="utf-8-sig")

    print("\n【实验一】5 分钟后的压力、80%预测区间、移架预警")
    t0 = time.time()
    table5, info5 = z5.predict_next(A, B, times)
    print(info5, f"用时 {time.time() - t0:.1f} 秒")
    print(table5.head(5).to_string(index=False))
    table5.to_csv(out / "5分钟压力预测.csv", index=False, encoding="utf-8-sig")

    # 回看：假设现在是 2025-12-15 03:00（生产期），只用到这一刻为止的数据，再和 5 分钟后的实际读数比较
    k = int(times.searchsorted(pd.Timestamp("2025-12-15 03:00")))
    if 24 <= k < len(times) - 1:
        tb, inf = z5.predict_next(A[:k + 1], B[:k + 1], times[:k + 1])
        tb["5分钟后实际_MPa"] = A[k + 1]
        err = (tb["预测压力_MPa"] - tb["5分钟后实际_MPa"]).abs().mean()
        print(f"\n回看 {inf['数据最后时刻']}：移架预警的支架 {inf['移架预警的支架']}；"
              f"与5分钟后实际读数的平均绝对误差 {err:.2f} MPa")
        print(tb[tb["移架预警"]].head(5).to_string(index=False))

    print(f"\n全部支架的结果已保存到 {out / '前方压力水平预测.csv'}、{out / '5分钟压力预测.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
