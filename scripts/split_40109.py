"""把 40109 总表拆成“历史导入表”和“mock 回放表”（格式与原宽表完全一致）。

    python scripts/split_40109.py                # 默认：前 400 刀 → 历史，其余 → mock
    python scripts/split_40109.py --history-cuts 400

输入  datas/40109总推进距离矿压数据.xlsx（2 行表头 + 逐刀数据，保持不动）
输出  datas/40109历史_1-400刀.xlsx           用于新建面后“导入历史”
      datas/40109mock_401-422刀.xlsx          用于 opcua_mock_server_40109.bat 回放
刀号、推进距离、进刀时间、压力值原样保留，不做任何插值/加噪；可重复运行，结果确定。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "datas" / "40109总推进距离矿压数据.xlsx"
HEADER_ROWS = 2  # 第 1 行是标题，第 2 行是列名


def split(source: Path, history_cuts: int, out_dir: Path) -> tuple[Path, Path]:
    wb = openpyxl.load_workbook(source, read_only=True, data_only=True)
    ws = wb.worksheets[0]
    rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
    wb.close()
    header, data = rows[:HEADER_ROWS], [r for r in rows[HEADER_ROWS:] if r and r[0] is not None]
    if not data:
        raise SystemExit(f"{source} 没有数据行")
    cut_nos = [int(r[0]) for r in data]
    if cut_nos != list(range(cut_nos[0], cut_nos[0] + len(cut_nos))):
        raise SystemExit("相对刀数不连续，拒绝拆分")
    if not 0 < history_cuts < len(data):
        raise SystemExit(f"history-cuts 必须在 1..{len(data) - 1} 之间")
    first_mock = cut_nos[history_cuts]
    last_mock = cut_nos[-1]
    parts = {
        out_dir / f"40109历史_{cut_nos[0]}-{cut_nos[history_cuts - 1]}刀.xlsx": data[:history_cuts],
        out_dir / f"40109mock_{first_mock}-{last_mock}刀.xlsx": data[history_cuts:],
    }
    for path, part in parts.items():
        out = openpyxl.Workbook()
        sheet = out.active
        sheet.title = ws.title
        for row in header + part:
            sheet.append(list(row))
        out.save(path)
        print(f"{path.name}：{len(part)} 刀（第 {int(part[0][0])}–{int(part[-1][0])} 刀）")
    first, second = parts
    return first, second


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--history-cuts", type=int, default=400, help="前多少刀作为历史；默认 400")
    ap.add_argument("--out-dir", type=Path, default=SOURCE.parent)
    args = ap.parse_args(argv)
    split(args.source, args.history_cuts, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
