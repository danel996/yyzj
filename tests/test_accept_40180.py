"""40180 验收脚本的数据库、热力图和日志检查；不启动真实 serve。"""
from __future__ import annotations

import sqlite3
import time

import pytest

from scripts import accept_40180 as acc


def _db(tmp_path, *, max_cut=950, present=range(901, 951), after=0,
        gap=(800, 900, 100)):
    path = tmp_path / "yyzj.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE cuts (face_id TEXT, cut_no INTEGER);
        CREATE TABLE opc_gaps (id INTEGER PRIMARY KEY, face_id TEXT, started_at TEXT,
            cuts_before INTEGER, cuts_after INTEGER, confirmed_missing INTEGER, note TEXT);
    """)
    for cut in present:
        conn.execute("INSERT INTO cuts VALUES ('f', ?)", (cut,))
    for cut in range(951, 951 + after):
        conn.execute("INSERT INTO cuts VALUES ('f', ?)", (cut,))
    conn.execute("INSERT INTO cuts VALUES ('f', ?)", (max_cut,))
    if gap:
        conn.execute("INSERT INTO opc_gaps (face_id, started_at, cuts_before, cuts_after,"
                     " confirmed_missing, note) VALUES ('f','2026-01-01',?,?,?,?)",
                     (*gap, "operator anchor：测试"))
    conn.commit()
    conn.close()
    return path


def test_db_snapshot_and_verify_pass(tmp_path):
    snap = acc.db_snapshot(_db(tmp_path), "f")
    assert snap["max_cut"] == 950
    assert snap["after_951"] == 0
    assert snap["gap"] == {"cuts_before": 800, "cuts_after": 900, "confirmed_missing": 100}
    assert acc.verify_db(snap) == []


def test_verify_db_reports_missing_and_extra_cuts(tmp_path):
    snap = acc.db_snapshot(_db(tmp_path, present=range(901, 941), after=2), "f")
    problems = acc.verify_db(snap)
    assert any("缺少第 901–950 刀" in item for item in problems)
    assert any("停机段后不应有刀" in item for item in problems)


def test_verify_heatmap_pass_and_fail():
    good = {
        "minute_count": 10,
        "cuts": [{"cut_no": n} for n in range(901, 951)],
        "anchors": [{"from_cut": 800, "to_cut": 900}],
        "stalled": [1, 2, 3],
    }
    assert acc.verify_heatmap(good) == []
    bad = {"minute_count": 0, "cuts": [], "anchors": [], "stalled": []}
    assert len(acc.verify_heatmap(bad)) == 4


def test_scan_errors_uses_offset_and_ignores_warnings(tmp_path):
    path = tmp_path / "serve.log"
    path.write_text("old ERROR\nWARNING 正常\n", encoding="utf-8")
    offset = path.stat().st_size
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("2026-11-21 ERROR 判刀失败\nWARNING 只是告警\n")
    errors = acc.scan_errors(path, offset)
    assert len(errors) == 1 and "判刀失败" in errors[0]


def test_scan_errors_flags_mock_progress_mismatch(tmp_path):
    path = tmp_path / "serve.log"
    path.write_text("WARNING face=f mock 当前回放原表第 950 刀，但工作面下一刀是第 951 刀\n",
                    encoding="utf-8")
    assert acc.scan_errors(path)


def test_scan_errors_resets_offset_after_log_rotation(tmp_path):
    path = tmp_path / "serve.log"
    path.write_text("2026-11-21 ERROR 新文件里的错误\n", encoding="utf-8")
    assert acc.scan_errors(path, offset=10_000)  # 旧文件更大，已轮转


def test_wait_job_failed_status_is_not_swallowed():
    class FakeApi:
        def get(self, path):
            return {"status": "failed", "message": "训练失败"}

    with pytest.raises(RuntimeError, match="训练失败"):
        acc.wait_job(FakeApi(), 1, time.monotonic() + 1)


def test_wait_db_timeout_stops(tmp_path):
    with pytest.raises(TimeoutError):
        acc.wait_db(None, "f", tmp_path / "missing.db", lambda s: False,
                    time.monotonic() - 1, "测试")


def test_heatmap_window_uses_actual_minutes(tmp_path):
    path = tmp_path / "yyzj.db"
    conn = sqlite3.connect(path)
    conn.executescript("CREATE TABLE opc_minutes (face_id TEXT, minute TEXT);")
    conn.execute("INSERT INTO opc_minutes VALUES ('f','2026-10-09 00:00:00')")
    conn.execute("INSERT INTO opc_minutes VALUES ('f','2026-10-12 00:00:00')")
    conn.commit()
    conn.close()
    window = acc.heatmap_window(path, "f")
    assert window == {"start": "2026-10-08 23:00:00", "end": "2026-10-12 01:00:00"}


def test_face_payload_matches_40180_preset():
    payload = acc.face_payload("x")
    assert payload["n_supports"] == 221
    assert payload["algorithms"] == ["LightGBM"]
    assert payload["source"]["url"] == "opc.tcp://127.0.0.1:40180"
    assert payload["source"]["demo_cut_seconds"] == 5
    assert payload["source"]["demo_interval_seconds"] == 3600
    assert payload["recognizer"]["id"] == "40180-20261121"
    assert payload["recognizer"]["maintenance_start_hour"] == 0
