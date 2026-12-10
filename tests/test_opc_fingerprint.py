"""OPC 冻结体检与分钟证据补录。"""
from io import BytesIO

import pandas as pd
import pytest

from yyzj.server import opc_import
from yyzj.server.heatmap import normalize_backfill
from yyzj.storage.db import Db


def _db(tmp_path, rows):
    db = Db(tmp_path / "opc.db")
    for minute, left, right in rows:
        db.upsert_minute("face-1", minute, left, right)
    return db


def _rows(n, right=30.0):
    return [(f"2026-12-08 {i // 60:02d}:{i % 60:02d}:00", [30.0, 31.0], [right, 32.0])
            for i in range(n)]


def test_fingerprint_29_rows_not_frozen(tmp_path):
    db = _db(tmp_path, _rows(29))
    fp = db.minute_fingerprint("face-1")
    assert fp["rows"] == 29 and fp["distinct"] == 1
    assert fp["unchanged_minutes"] == 29
    assert fp["frozen"] is False


def test_fingerprint_30_rows_frozen(tmp_path):
    db = _db(tmp_path, _rows(30))
    assert db.minute_fingerprint("face-1")["frozen"] is True


def test_fingerprint_right_changing_not_frozen(tmp_path):
    rows = _rows(30)
    rows[-1] = (rows[-1][0], rows[-1][1], [99.0, 32.0])
    db = _db(tmp_path, rows)
    fp = db.minute_fingerprint("face-1")
    assert fp["distinct"] == 2
    assert fp["unchanged_minutes"] == 1  # 仅最新分钟右前变化
    assert fp["frozen"] is False


def test_fingerprint_empty(tmp_path):
    fp = Db(tmp_path / "empty.db").minute_fingerprint("face-1")
    assert fp == {"rows": 0, "distinct": 0, "first": None, "last": None,
                  "unchanged_minutes": 0, "frozen": False}


def test_normalize_backfill():
    rows = normalize_backfill([
        {"minute": "2026-12-10T03:25:45", "left": [30.1234, None], "right": [31.0, 32.0]},
    ], 2)
    assert rows == [{"minute": "2026-12-10 03:25:00",
                     "left": [30.1234, None], "right": [31.0, 32.0]}]
    with pytest.raises(ValueError):
        normalize_backfill([{"minute": "bad", "left": [1, 2], "right": [1, 2]}], 2)
    with pytest.raises(ValueError):
        normalize_backfill([{"minute": "2026-12-10 03:25:00", "left": [1], "right": [1, 2]}], 2)
    with pytest.raises(ValueError):
        normalize_backfill([{"minute": "2026-12-10 03:25:00", "left": [float("inf"), 2],
                             "right": [1, 2]}], 2)


def test_upsert_minutes_batch(tmp_path):
    db = Db(tmp_path / "backfill.db")
    rows = normalize_backfill([
        {"minute": "2026-12-10 03:25:00", "left": [30.12345, 31.0], "right": [32.0, 33.0]},
        {"minute": "2026-12-10 03:26:00", "left": [30.2, 31.1], "right": [32.1, 33.1]},
    ], 2)
    assert db.upsert_minutes("face-1", rows) == 2
    items = db.list_minutes("face-1")
    assert [i["minute"] for i in items] == ["2026-12-10 03:25:00", "2026-12-10 03:26:00"]
    assert items[0]["left"] == [30.123, 31.0]  # to_json_values 保留 3 位
    # 相同 minute 覆盖，不新增行
    rows[0]["left"] = [40.0, 41.0]
    db.upsert_minutes("face-1", rows)
    assert db.minute_fingerprint("face-1")["rows"] == 2
    assert db.list_minutes("face-1")[0]["left"] == [40.0, 41.0]


def _xlsx(rows, columns):
    buf = BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        pd.DataFrame(rows, columns=columns).to_excel(writer, index=False, sheet_name="minutes")
        writer.close()
    return buf.getvalue()


def test_xlsx_template_and_parse(tmp_path):
    raw = opc_import.build_template_xlsx("face-1", 2)
    frame = pd.read_excel(BytesIO(raw))
    assert list(frame.columns) == ["minute", "L1", "L2", "R1", "R2"]
    assert len(frame) == 1

    cols = opc_import._columns(2)
    rows = opc_import.parse_backfill_xlsx(_xlsx([
        ["2026-12-10T03:25:45", 30.1234, None, 31, 32],
        ["2026-12-10 03:26:00", 30.2, 31.1, 32.1, 33.1],
    ], cols), 2)
    assert rows == [
        {"minute": "2026-12-10 03:25:00", "left": [30.1234, None], "right": [31.0, 32.0]},
        {"minute": "2026-12-10 03:26:00", "left": [30.2, 31.1], "right": [32.1, 33.1]},
    ]
    with pytest.raises(ValueError):
        opc_import.parse_backfill_xlsx(_xlsx([["bad", 1, 2, 3, 4]], cols), 2)
    short = BytesIO()
    with pd.ExcelWriter(short, engine="openpyxl") as writer:
        pd.DataFrame([["2026-12-10 03:25:00", 1, 2, 3]],
                     columns=["minute", "L1", "L2", "R1"]).to_excel(
                         writer, index=False, sheet_name="minutes")
        writer.close()
    with pytest.raises(ValueError):
        opc_import.parse_backfill_xlsx(short.getvalue(), 2)
    with pytest.raises(ValueError):
        opc_import.parse_backfill_xlsx(_xlsx([["2026-12-10 03:25:00", "x", 2, 3, 4]], cols), 2)
