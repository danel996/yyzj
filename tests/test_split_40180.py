"""40180 数据拆分：默认 800 刀、文件命名、原表不变和非连续拒绝。"""
from pathlib import Path

import openpyxl
import pytest

from scripts import split_40180
from scripts.split_40180 import HISTORY_CUTS, PREFIX, split


def _make_workbook(path: Path, rows: int = 10, supports: int = 3) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "矿压"
    ws.append(["相对刀数", "推进距离/m", "进刀时间", *[f"{i}#" for i in range(1, supports + 1)]])
    for cut in range(1, rows + 1):
        ws.append([cut, cut, f"2026-01-01 0{cut % 10}:00:00", *[30.0 + cut + i for i in range(supports)]])
    wb.save(path)


def test_defaults_are_800_and_40180():
    assert HISTORY_CUTS == 800
    assert PREFIX == "40180"


def test_split_small_workbook_keeps_values_and_names(tmp_path):
    source = tmp_path / "source.xlsx"
    _make_workbook(source)
    before = source.read_bytes()

    history, mock = split(source, 4, tmp_path, n_supports=3)

    assert history.name == "40180历史_1-4刀.xlsx"
    assert mock.name == "40180mock_5-10刀.xlsx"
    assert source.read_bytes() == before

    hist = openpyxl.load_workbook(history, read_only=True, data_only=True).active
    mock_ws = openpyxl.load_workbook(mock, read_only=True, data_only=True).active
    hist_rows = [r for r in hist.iter_rows(values_only=True) if r and r[0] is not None]
    mock_rows = [r for r in mock_ws.iter_rows(values_only=True) if r and r[0] is not None]
    assert len(hist_rows) == 5      # 表头 + 4 刀
    assert len(mock_rows) == 7      # 表头 + 6 刀
    assert int(hist_rows[1][0]) == 1 and int(hist_rows[-1][0]) == 4
    assert int(mock_rows[1][0]) == 5 and int(mock_rows[-1][0]) == 10


def test_non_contiguous_cuts_are_rejected(tmp_path):
    source = tmp_path / "source.xlsx"
    _make_workbook(source)
    wb = openpyxl.load_workbook(source)
    wb.active.cell(row=4, column=1, value=99)
    wb.save(source)
    with pytest.raises(SystemExit, match="不连续"):
        split(source, 3, tmp_path, n_supports=3)


def test_wrong_support_count_is_rejected(tmp_path):
    source = tmp_path / "source.xlsx"
    _make_workbook(source)
    with pytest.raises(SystemExit, match="支架列数"):
        split(source, 3, tmp_path, n_supports=4)


def test_required_last_cut_is_rejected_when_source_is_short(tmp_path):
    source = tmp_path / "source.xlsx"
    _make_workbook(source, rows=10)
    with pytest.raises(SystemExit, match="早于验收"):
        split(source, 4, tmp_path, n_supports=3, require_last_cut=1000)
