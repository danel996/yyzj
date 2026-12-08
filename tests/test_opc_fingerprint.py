"""OPC 冻结体检：只按完整快照判定，不把左右分列误判。"""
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
