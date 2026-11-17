"""导出：标准逐刀表 → 可被历史导入器原样读回。"""
from __future__ import annotations

from io import BytesIO

import pandas as pd
from fastapi.testclient import TestClient

from yyzj.core import exporter
from yyzj.core.data import load_history_file
from yyzj.server.app import create_app
from yyzj.storage.db import Db
from tests._util import load_test_config


def _seed(db: Db, face: str, n: int, count: int = 5) -> None:
    for i in range(count):
        cut_no = 1 + i
        db.insert_cut(face, cut_no, round(0.865 * cut_no, 3),
                      f"2026-11-16 16:{i:02d}:00", [30.0 + (i % 3)] * n,
                      "opcua", "auto_approved", {"ok": True, "excluded": []},
                      time_source="opc")


def test_export_bytes_round_trips_through_history_loader(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=8)
    db = Db(cfg.db_path)
    _seed(db, cfg.face.id, 8, count=5)

    payload, name = exporter.export_bytes(cfg, db)
    assert name.startswith("逐刀表_40109_1-5_") and name.endswith(".xlsx")

    path = tmp_path / name
    path.write_bytes(payload)
    table, info = load_history_file(path, n_supports=8)
    assert info.cut_count == 5
    assert list(table.cut_no) == [1, 2, 3, 4, 5]
    assert table.cut_time[0] == "2026-11-16 16:00:00"
    assert abs(float(table.distance_m[-1]) - 4.325) < 1e-6
    assert float(table.values[0][0]) == 30.0


def test_export_to_file_writes_under_workspace(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=8)
    db = Db(cfg.db_path)
    _seed(db, cfg.face.id, 8, count=2)
    path = exporter.export_to_file(cfg, db)
    assert path.is_file() and path.parent.name == "exports"

    empty = load_test_config(tmp_path, fid="40110", n_supports=8)
    try:
        exporter.export_to_file(empty, Db(empty.db_path))
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("空库应报错而不是产出空文件")


def test_export_endpoint_returns_xlsx(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=8)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt.db, "40109", 8, count=3)
        res = client.get("/api/v1/export", params={"face": "40109"})
        assert res.status_code == 200
        assert "spreadsheetml" in res.headers["content-type"]
        assert "filename*=UTF-8''" in res.headers["content-disposition"]
        frame = pd.read_excel(BytesIO(res.content), sheet_name="逐刀表")
        assert list(frame.columns[:3]) == ["相对刀数", "推进距离/m", "进刀时间"]
        assert len(frame) == 3
