from io import BytesIO

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server import cut_correction as correction
from yyzj.server.app import create_app
from yyzj.storage.db import Db


def anchors():
    return [{"time": "2026-12-01 08:00:00", "count": 10},
            {"time": "2026-12-01 10:00:00", "count": 12}]


def insert(db, face, cut, stamp):
    db.insert_cut(face, cut, cut * .8, stamp, [30, 31, 32, 33], "opcua", "approved", {})


def test_apply_and_stale_preview(tmp_path):
    db = Db(tmp_path / 'db.sqlite')
    insert(db, 'f', 1, "2026-12-01 08:00:00")
    insert(db, 'f', 2, "2026-12-01 09:00:00")
    insert(db, 'f', 3, "2026-12-01 10:00:00")
    insert(db, 'f', 4, "2026-12-01 11:00:00")
    p = correction.preview(db, 'f', anchors(), .8)
    assert p['can_apply']
    assert [r['new_cut'] for r in p['changes']] == [10, 11, 12, 13]
    before = db.list_cuts('f')
    correction.apply(db, 'f', anchors(), .8, p['token'])
    after = db.list_cuts('f')
    assert [r['cut_no'] for r in after] == [10, 11, 12, 13]
    assert [r['values'] for r in before] == [r['values'] for r in after]
    assert [r['cut_time'] for r in before] == [r['cut_time'] for r in after]
    assert db.get_numbering('f')['next_cut_no'] == 14
    assert after[0]['distance_m'] == 8
    with pytest.raises(ValueError, match='变化'):
        correction.apply(db, 'f', anchors(), .8, p['token'])
    # 向下重编号同样支持，临时负号不能受主键移动顺序影响。
    a = [{**r, 'count': r['count'] - 9} for r in anchors()]
    p = correction.preview(db, 'f', a, .8)
    correction.apply(db, 'f', a, .8, p['token'])
    assert [r['cut_no'] for r in db.list_cuts('f')] == [1, 2, 3, 4]


def test_collision_is_atomic(tmp_path):
    db = Db(tmp_path / 'db.sqlite')
    for i in range(1, 4):
        insert(db, 'f', i, f"2026-12-01 08:0{i}:00")
    p = correction.preview(db, 'f', anchors(), .8)
    assert not p['can_apply']
    with pytest.raises(ValueError):
        correction.apply(db, 'f', anchors(), .8, p['token'])
    assert [r['cut_no'] for r in db.list_cuts('f')] == [1, 2, 3]


@pytest.mark.parametrize('rows', [
    [{'time': 'bad', 'count': 1}],
    [{'time': '2026-12-01 08:00:00', 'count': 1.5}],
    [{'time': '2026-12-01 08:00:00', 'count': -1}],
    [{'time': '2026-12-01 08:00:00', 'count': 1}] * 2,
    [{'time': '2026-12-01 08:00:00', 'count': 2}, {'time': '2026-12-01 09:00:00', 'count': 1}],
    [],
])
def test_invalid_anchors(rows):
    with pytest.raises(ValueError):
        correction.normalize(rows)


def test_empty_history_and_stopped_interval(tmp_path):
    db = Db(tmp_path / 'db.sqlite')
    a = [{**r, 'count': 800} for r in anchors()]
    p = correction.preview(db, 'f', a, .8)
    correction.apply(db, 'f', a, .8, p['token'])
    assert db.max_cut('f') == 0
    assert db.get_numbering('f')['next_cut_no'] == 801
    assert db.get_settings({correction.KEY: []})[correction.KEY] == a


def test_model_invalidation_and_face_isolation(tmp_path):
    db = Db(tmp_path / 'db.sqlite')
    insert(db, 'f', 1, "2026-12-01 08:00:00")
    insert(db, 'other', 1, "2026-12-01 08:00:00")
    with db.conn() as c:
        c.execute("INSERT INTO model_versions(version,face_id,status) VALUES ('v0001','f','active')")
        c.execute("INSERT INTO model_versions(version,face_id,status) VALUES ('v0002','other','active')")
        c.execute("INSERT INTO predictions(face_id,target_cut) VALUES ('f',2)")
    p = correction.preview(db, 'f', anchors(), .8)
    correction.apply(db, 'f', anchors(), .8, p['token'])
    with db.conn() as c:
        assert c.execute("SELECT status FROM model_versions WHERE version='v0001'").fetchone()[0] == 'rejected'
        assert c.execute("SELECT status FROM model_versions WHERE version='v0002'").fetchone()[0] == 'active'
        assert c.execute("SELECT COUNT(*) FROM predictions WHERE face_id='f'").fetchone()[0] == 0
    assert db.max_cut('other') == 1


def test_blank_history_can_enable_cutting_without_fabricated_pressure(tmp_path):
    import asyncio
    from types import SimpleNamespace
    from yyzj.ingest.opcua.loop import _history_imported
    db = Db(tmp_path / 'db.sqlite')
    rt = SimpleNamespace(db=db, face_id='f')
    async def run(fn, *args):
        return fn(*args)
    assert not asyncio.run(_history_imported(rt, run))
    p = correction.preview(db, 'f', anchors(), .8, origin=12)
    correction.apply(db, 'f', anchors(), .8, p['token'], origin=12)
    assert asyncio.run(_history_imported(rt, run))
    assert db.list_cuts('f') == []
    assert p['next_distance_m'] == 22.4


def test_api_template_preview_backup_and_apply(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=4)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        template = client.get('/api/v1/opc/cut-correction/template')
        assert template.status_code == 200
        assert list(pd.read_excel(BytesIO(template.content)).columns) == ['time', 'cumulative_cuts']
        assert template.headers['content-disposition'].endswith('cut-correction-40109.xlsx')
        assert correction.parse_xlsx(template.content) == [
            {'time': '2026-12-01 08:00:00', 'count': 800},
            {'time': '2026-12-01 16:00:00', 'count': 810},
        ]
        payload = BytesIO()
        pd.DataFrame({'时间': [r['time'] for r in anchors()],
                      '累计刀数': [r['count'] for r in anchors()]}).to_excel(payload, index=False)
        p = client.post('/api/v1/opc/cut-correction/preview',
                        files={'file': ('counts.xlsx', payload.getvalue())}).json()
        assert p['can_apply']
        assert client.app.state.svc.db.get_numbering(cfg.face.id)['next_cut_no'] is None
        client.app.state.supervisor.trainer_running = lambda: True
        assert client.post('/api/v1/opc/cut-correction/apply', json=p).status_code == 409
        client.app.state.supervisor.trainer_running = lambda: False
        result = client.post('/api/v1/opc/cut-correction/apply', json=p)
        assert result.status_code == 200, result.text
        from pathlib import Path
        assert Path(result.json()['backup']).is_file()
        assert client.get('/api/v1/opc/cut-correction').json()['anchors'] == anchors()
        assert client.post('/api/v1/opc/cut-correction/apply', json=p).status_code == 409


def test_zero_count_anchor_allowed(tmp_path):
    db = Db(tmp_path / "db.sqlite")
    insert(db, "f", 1, "2026-12-01 08:00:00")
    insert(db, "f", 2, "2026-12-01 09:00:00")
    a = [{"time": "2026-12-01 08:00:00", "count": 0},
         {"time": "2026-12-01 09:00:00", "count": 1}]
    p = correction.preview(db, "f", a, .8)
    assert p["can_apply"], p["errors"]
    correction.apply(db, "f", a, .8, p["token"])
    assert [r["cut_no"] for r in db.list_cuts("f")] == [0, 1]


def test_history_time_formats_normalized(tmp_path):
    db = Db(tmp_path / "db.sqlite")
    insert(db, "f", 1, "2026-12-01T08:00:00")
    insert(db, "f", 2, "2026-12-01T09:00:00")
    insert(db, "f", 3, "2026-12-01 10:00:00.123456")
    insert(db, "f", 4, "2026-12-01 11:00:00+08:00")
    p = correction.preview(db, "f", anchors(), .8)
    assert isinstance(p, dict) and "errors" in p
    changed = {r["old_cut"]: r["new_cut"] for r in p["changes"]}
    assert changed.get(1) == 10
    assert changed.get(2) == 11
    assert changed.get(3) == 12


def test_apply_audit_keeps_removed_operator_records(tmp_path):
    import json
    db = Db(tmp_path / "db.sqlite")
    insert(db, "f", 1, "2026-12-01 08:00:00")
    with db.conn() as c:
        c.execute("INSERT INTO cut_anchors(face_id,anchor_cut,anchor_distance_m,mode,operator,note,created_at) "
                  "VALUES (\x27f\x27,7,5.6,\x27forward\x27,\x27op\x27,\x27manual\x27,\x272026-12-01 07:00:00\x27)")
        c.execute("INSERT INTO opc_gaps(face_id,started_at,note) "
                  "VALUES (\x27f\x27,\x272026-12-01 07:30:00\x27,\x27operator anchor test\x27)")
    p = correction.preview(db, "f", anchors(), .8)
    correction.apply(db, "f", anchors(), .8, p["token"])
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM cut_anchors WHERE face_id=\x27f\x27").fetchone()[0] == 0
        event = c.execute("SELECT data FROM events WHERE type=\x27cut_correction\x27 "
                          "ORDER BY id DESC LIMIT 1").fetchone()[0]
    payload = json.loads(event)
    assert payload["removed_anchors"][0]["note"] == "manual"
    assert payload["removed_gaps"][0]["note"] == "operator anchor test"


def test_anchor_only_invalidates_model(tmp_path):
    db = Db(tmp_path / "db.sqlite")
    with db.conn() as c:
        c.execute("INSERT INTO model_versions(version,face_id,status) VALUES (\x27v0001\x27,\x27f\x27,\x27active\x27)")
    a = [{"time": "2026-12-01 08:00:00", "count": 800}]
    p = correction.preview(db, "f", a, .8)
    assert p["changes"] == []
    correction.apply(db, "f", a, .8, p["token"])
    with db.conn() as c:
        assert c.execute("SELECT status FROM model_versions WHERE version=\x27v0001\x27").fetchone()[0] == "rejected"


def test_api_keeps_other_recognizer_active(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=4)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        db = client.app.state.svc.db
        with db.conn() as c:
            c.execute("INSERT OR REPLACE INTO settings(key,value) "
                      "VALUES (\x27recognizer_active:other\x27,\x27v0099\x27)")
        payload = BytesIO()
        pd.DataFrame({"time": [r["time"] for r in anchors()],
                      "cumulative_cuts": [r["count"] for r in anchors()]}).to_excel(payload, index=False)
        p = client.post("/api/v1/opc/cut-correction/preview",
                        files={"file": ("c.xlsx", payload.getvalue())}).json()
        assert p["can_apply"], p["errors"]
        res = client.post("/api/v1/opc/cut-correction/apply", json=p)
        assert res.status_code == 200, res.text
        assert "backup" in res.json()
        with db.conn() as c:
            assert c.execute("SELECT value FROM settings WHERE key=\x27recognizer_active:other\x27").fetchone()[0] == "v0099"


def test_data_change_lock_is_reentrant_file_lock(tmp_path):
    from yyzj.server.processes import _DataChangeLock
    lock = _DataChangeLock(tmp_path / "config.sqlite")
    with lock:
        assert lock.path.exists()
        with lock:
            pass
