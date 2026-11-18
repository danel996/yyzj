"""历史入库与 OPC 计刀门控：上传即入库、只导一次、历史未入库不产刀。"""
from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from tests._util import load_test_config
from yyzj.core import data as core_data
from yyzj.core.history_import import import_history
from yyzj.ingest.opcua.loop import _ingest_cycle, _minute_key
from yyzj.storage.db import Db


def _xlsx(path: Path, n: int = 2, cuts: int = 5) -> Path:
    header = ["相对刀数", "推进距离/m", "进刀时间"] + [f"{i}#" for i in range(1, n + 1)]
    rows = [header]
    for cut in range(1, cuts + 1):
        rows.append([cut, round(cut * 0.865, 3), f"2025-11-07 0{cut}:00:00"]
                    + [30.0 + cut + i for i in range(n)])
    pd.DataFrame(rows).to_excel(path, header=False, index=False)
    return path


def _load(cfg, path: Path):
    return core_data.load_history_file(path, n_supports=int(cfg.face.n_supports),
                                       support_spacing_m=cfg.face.support_spacing_m)


def test_import_history_writes_cuts_and_numbering(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    db = Db(cfg.db_path)
    table, info = _load(cfg, _xlsx(tmp_path / "h.xlsx"))

    meta = import_history(cfg, db, table, info, log=lambda *_: None)

    assert db.max_cut("40109") == 5
    rows = db.all_cuts("40109")
    # 历史是既成事实：一律 auto_approved，且带独立来源标记
    assert {r["source"] for r in rows} == {"history"}
    assert all(r["status"] == "auto_approved" for r in rows)
    numbering = db.get_numbering("40109")
    assert numbering["confirmed_until_cut"] == 5
    assert numbering["next_cut_no"] == 6
    assert meta["approved_cut_count"] == 5
    assert meta["source"] == "history"
    # 历史刀不进审核队列
    assert db.count_status("40109", "pending") == 0


def test_import_history_twice_is_a_noop(tmp_path):
    """框架层用 insert_cut 的 IGNORE 语义兜底；重复导入不会产生重复行。"""
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    db = Db(cfg.db_path)
    table, info = _load(cfg, _xlsx(tmp_path / "h.xlsx"))
    import_history(cfg, db, table, info, log=lambda *_: None)
    import_history(cfg, db, table, info, log=lambda *_: None)
    assert db.max_cut("40109") == 5
    assert len(db.all_cuts("40109")) == 5


def test_delete_history_source_keeps_live_cuts(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    db = Db(cfg.db_path)
    table, info = _load(cfg, _xlsx(tmp_path / "h.xlsx"))
    import_history(cfg, db, table, info, log=lambda *_: None)
    db.insert_cut("40109", 6, 5.19, "2025-11-07 06:00:00", [36.0, 37.0],
                  "opcua", "auto_approved", {"ok": True}, [])
    assert db.delete_cuts_by_source("40109", "history") == 5
    assert [c["cut_no"] for c in db.all_cuts("40109")] == [6]


def test_minute_key_truncates_to_whole_minute():
    assert _minute_key("2026-11-18 16:07:40") == "2026-11-18 16:07:00"
    assert _minute_key("2026-11-18 16:07:00") == "2026-11-18 16:07:00"
    assert _minute_key("") == ""


class _FakeDb:
    def __init__(self, max_cut: int):
        self.value = max_cut
        self.face = "40109"

    def max_cut(self, face_id):
        return self.value


class _FakeRecognizer:
    def __init__(self, events):
        self.events = events
        self.delivered: list[int] = []
        self.dropped: list[int] = []

    def ingest(self, frame, flag):
        return None

    def take_new_events(self):
        events, self.events = self.events, []
        return events

    def mark_event_delivered(self, cut_no):
        self.delivered.append(int(cut_no))

    def drop_event(self, cut_no):
        self.dropped.append(int(cut_no))
        return True


class _FakeService:
    def __init__(self):
        self.cuts = []

    def ingest_cut(self, cut, tag):
        self.cuts.append((cut, tag))
        return []


class _Rt:
    def __init__(self, db):
        self.face_id = "40109"
        self.db = db
        self.svc = _FakeService()
        self.ingest_lock = asyncio.Lock()


def _event(cut_no: int) -> dict:
    return {"相对刀数": cut_no, "推进距离_m": cut_no * 0.865,
            "进刀时间": "2025-11-07 10:00:00", "源时间": "2025-11-07 10:00:00",
            "时间来源": "opc", "left": [30.0, 31.0]}


def test_opc_cycle_is_gated_until_history_imported(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)

    async def run(fn, *a, **kw):
        return fn(*a, **kw)

    async def scenario():
        rt = _Rt(_FakeDb(0))
        rec = _FakeRecognizer([_event(1)])
        count = await _ingest_cycle(rt, cfg.for_face("40109"), run, rec,
                                    lambda *a, **kw: None, frame=None)
        assert count == 0
        assert rt.svc.cuts == []
        assert rec.dropped == [1]  # 事件从 state 删除，不会下次启动又冒出来，也不挡导入改起点
        assert rec.delivered == []

        rt.db.value = 5  # 历史导入完成
        rec.events = [_event(6)]
        count = await _ingest_cycle(rt, cfg.for_face("40109"), run, rec,
                                    lambda *a, **kw: None, frame=None)
        assert count == 1
        assert [c[0]["cut_no"] for c in rt.svc.cuts] == [6]

    asyncio.run(scenario())


def test_minutes_retention_follows_face_config(tmp_path):
    from yyzj.ingest.opcua import loop

    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    cfg.source.minutes_keep_days = 3
    db = Db(cfg.db_path)
    # 两条记录：一条早已过期，一条在保留期内
    db.upsert_minute("40109", "2020-01-01 00:00:00", [30.0], [31.0])
    db.upsert_minute("40109", "2999-01-01 00:00:00", [30.0], [31.0])

    class _Rt:
        face_id = "40109"
        db_ = db

    rt = _Rt()
    rt.db = db
    rows = [{"采集时间": "2999-01-01 00:00:33", "支架编号": 1,
             "左前立柱压力": 30.0, "右前立柱压力": 31.0}]
    loop._last_prune.clear()
    asyncio.run(loop._persist_minutes(rt, cfg, rows))

    items = db.list_minutes("40109", limit=10)
    assert [i["minute"] for i in items] == ["2999-01-01 00:00:00"]


def test_history_supports_returns_latest_window(tmp_path):
    """单支架趋势默认取最近 N 刀；显式范围时按范围取。"""
    from fastapi.testclient import TestClient

    from yyzj.server.app import create_app

    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        rt = client.app.state.registry.get("40109")
        for i in range(1, 6):
            rt.db.insert_cut("40109", i, i * 0.865, f"2025-11-0{i} 10:00:00",
                             [30.0 + i, 31.0 + i], "history", "auto_approved", {})
        latest = client.get("/api/v1/history/supports/1?limit=2").json()["items"]
        assert [i["cut_no"] for i in latest] == [4, 5]
        ranged = client.get("/api/v1/history/supports/1?from_cut=2&to_cut=3").json()["items"]
        assert [i["cut_no"] for i in ranged] == [2, 3]
