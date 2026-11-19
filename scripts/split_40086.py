"""把 40108 原始总表拆成 40086 面的“历史导入表”和“mock 回放表”（格式与原宽表完全一致）。

    python scripts/split_40086.py                # 默认：前 1000 刀 → 历史，其余 → mock
    python scripts/split_40086.py --history-cuts 1000

输入  datas/40108工作面矿压数据_左前立柱.xlsx（现场 40108 的原始总表，保持不动）
输出  datas/40086历史_1-1000刀.xlsx          用于 40086 面新建后“导入历史”
      datas/40086mock_1001-1025刀.xlsx         用于 opcua_mock_server_40086.bat 回放
40086 是独立 mock 面编号，避免和现场 40108 冲突；刀号、推进距离、进刀时间、压力值
原样保留，不做任何插值/加噪；可重复运行，结果确定。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "datas" / "40108工作面矿压数据_左前立柱.xlsx"
HEADER_ROWS = 1  # 第 1 行就是列名（与 40109 的 2 行表头不同）
PREFIX = "40086"


def _cut_no(value, row_no: int) -> int:
    """把第一列刀号转成整数；非整数直接报错，避免浮点截断悄悄改刀号。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise SystemExit(f"第 {row_no} 行刀号不是数字：{value!r}") from None
    if not number.is_integer():
        raise SystemExit(f"第 {row_no} 行刀号不是整数：{value!r}")
    return int(number)


def split(source: Path, history_cuts: int, out_dir: Path) -> tuple[Path, Path]:
    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    sheet_title = ws.title
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    header = rows[:HEADER_ROWS]
    data = [r for r in rows[HEADER_ROWS:] if r and r[0] is not None]
    if not data:
        raise SystemExit(f"{source} 没有数据行")
    cut_nos = [_cut_no(r[0], i + HEADER_ROWS + 1) for i, r in enumerate(data)]
    if cut_nos != list(range(cut_nos[0], cut_nos[0] + len(cut_nos))):
        raise SystemExit("相对刀数不连续，拒绝拆分")
    if not 0 < history_cuts < len(data):
        raise SystemExit(f"history-cuts 必须在 1..{len(data) - 1} 之间")
    first_mock = cut_nos[history_cuts]
    last_mock = cut_nos[-1]
    parts = {
        out_dir / f"{PREFIX}历史_{cut_nos[0]}-{cut_nos[history_cuts - 1]}刀.xlsx":
            data[:history_cuts],
        out_dir / f"{PREFIX}mock_{first_mock}-{last_mock}刀.xlsx": data[history_cuts:],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    for path, part in parts.items():
        out = openpyxl.Workbook()
        sheet = out.active
        sheet.title = sheet_title
        for row in header + part:
            sheet.append(list(row))
        out.save(path)
        print(f"{path.name}：{len(part)} 刀（第 {int(part[0][0])}–{int(part[-1][0])} 刀）")
    first, second = parts
    return first, second


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--history-cuts", type=int, default=1000,
                    help="前多少刀作为历史；默认 1000")
    ap.add_argument("--out-dir", type=Path, default=SOURCE.parent)
    args = ap.parse_args(argv)
    split(args.source, args.history_cuts, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
