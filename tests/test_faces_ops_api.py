"""工作面 CRUD、任务、重置、系统配置。"""
import pathlib
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app
from yyzj.storage.db import Db


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    return TestClient(create_app(cfg, background=False, store=cfg.store)), cfg


def test_bootstrap_job_is_queued(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        res = client.post("/api/v1/faces/40109/bootstrap", json={"algorithms": ["RF_LSTM"], "force": True})
        assert res.status_code == 200, res.text
        job = res.json()["job"]
        assert job["status"] == "queued" and job["kind"] == "bootstrap"
        jobs = client.get("/api/v1/jobs?face=40109").json()
        assert jobs[0]["id"] == job["id"]
        # 同面重复提交被拒绝
        res = client.post("/api/v1/faces/40109/bootstrap", json={"algorithms": ["RF_LSTM"]})
        assert res.status_code == 409
        assert client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200


def test_create_face_generates_id(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        from tests._util import face_payload
        payload = face_payload(tmp_path, fid="ignored", n_supports=172)
        payload.pop("id")
        payload["recognizer"]["state"] = "var/faces/pending/recognizer_state.json"
        payload["source"]["tag"] = "opcua"
        res = client.post("/api/v1/faces", json=payload)
        assert res.status_code == 200, res.text
        generated = res.json()["id"]
        assert generated.startswith("face-")
        assert client.get(f"/api/v1/faces/{generated}").status_code == 200


def test_reset_keeps_config_and_deletes_workspace(tmp_path):
    client, cfg = _client(tmp_path)
    with client:
        workspace = cfg.workspaces_dir / "40109"
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "dummy.txt").write_text("x", encoding="utf-8")
        res = client.post("/api/v1/faces/40109/reset", json={"confirm": "40109"})
        assert res.status_code == 200, res.text
        assert not workspace.exists()
        assert client.get("/api/v1/faces/40109").status_code == 200


def test_delete_face_removes_config(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        res = client.delete("/api/v1/faces/40109?confirm=40109&delete_data=false")
        assert res.status_code == 200, res.text
        assert client.get("/api/v1/faces/40109").status_code == 404
        assert client.get("/api/v1/faces").json() == []


def test_recognizer_status_and_training_job(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        res = client.get("/api/v1/faces/40109/recognizer")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["current"]["source"] == "builtin"
        assert data["current"]["face"] == "40108"
        assert "221" in data["current"]["warning"]
        assert data["progress"]["min_cuts"] >= 1
        assert data["versions"] == []

        res = client.post("/api/v1/faces/40109/recognizer/train", json={"force": False})
        assert res.status_code == 200, res.text
        job = res.json()["job"]
        assert job["kind"] == "recognizer" and job["status"] == "queued"
        assert client.post(f"/api/v1/jobs/{job['id']}/cancel").status_code == 200

        res = client.post("/api/v1/faces/40109/recognizer/v9999/activate")
        assert res.status_code == 422


def test_system_config_update_requires_restart(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        data = client.get("/api/v1/system/config").json()
        app = data["sections"]["app"]
        res = client.put("/api/v1/system/config/app",
                         json={"data": {**app["data"], "opc_mode": "active"}, "revision": app["revision"]})
        assert res.status_code == 200, res.text
        assert res.json()["restart_required"] is True
        assert client.get("/api/v1/healthz").json()["restart_required"] is True


def test_opc_heatmap_takes_min_per_bin_and_marks_cuts(tmp_path):
    """/opc/heatmap：5 分钟一片、每架取最小值（保留移架压降），无效值跳过；
    默认窗口以最近一条分钟证据为终点；叠加时间窗内的每刀与标定跳号。"""
    client, cfg = _client(tmp_path)
    with client:
        db = Db(cfg.db_path)
        n = 172
        base = datetime(2026, 11, 10, 8, 0, 0)

        def row(values):
            return values + [30.0] * (n - len(values))

        # 08:00–08:04 同一片：第 1 架 40→3（移架压降），第 2 架有 -1/200 无效值
        for k, (a, b) in enumerate([(40, 35), (3, -1), (38, 200), (41, 36), (42, 37)]):
            stamp = (base + timedelta(minutes=k)).strftime("%Y-%m-%d %H:%M:%S")
            db.upsert_minute("40109", stamp, row([a, b]), row([50, 50]))
        # 08:05 下一片
        db.upsert_minute("40109", "2026-11-10 08:05:00", row([45, 44]), row([10, 10]))
        db.insert_cut("40109", 7, 6.0, "2026-11-10 08:03:00", [30.0] * n,
                      "mock", "auto_approved", {})
        db.insert_cut("40109", 6, 5.0, "2026-11-01 08:00:00", [30.0] * n,
                      "mock", "auto_approved", {})
        db.add_anchor_gap("40109", "2026-11-10 08:03:00", 7, 20, 13)

        res = client.get("/api/v1/opc/heatmap?face=40109")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["bin_minutes"] == 5
        assert data["end"] == "2026-11-10 08:05:00"
        assert data["n_supports"] == n
        i0 = data["times"].index("2026-11-10 08:00:00")
        assert data["values"][i0][0] == 3.0
        assert data["values"][i0][1] == 35.0
        assert data["values"][i0 + 1][:2] == [45.0, 44.0]
        # 窗口外的第 6 刀不画
        assert [c["cut_no"] for c in data["cuts"]] == [7]
        assert data["cuts"][0]["bin"] == i0
        assert data["anchors"] == [{"at": "2026-11-10 08:03:00", "from_cut": 7,
                                    "to_cut": 20, "bin": i0}]

        right = client.get("/api/v1/opc/heatmap?face=40109&side=right").json()
        assert right["values"][i0 + 1][:2] == [10.0, 10.0]


def test_opc_heatmap_includes_correction_anchors_without_pressure(tmp_path):
    client, cfg = _client(tmp_path)
    with client:
        db = Db(cfg.db_path)
        db.put_settings({'cut_correction_anchors': [
            {'time': '2026-11-01 08:00:00', 'count': 500},
            {'time': '2026-11-10 08:01:00', 'count': 800},
            {'time': '2026-11-10 08:06:00', 'count': 801},
        ]})
        data = client.get('/api/v1/opc/heatmap?face=40109').json()
        assert data['minute_count'] == 0
        assert data['cuts'] == []
        assert data['end'] == '2026-11-10 08:06:00'
        assert [item['count'] for item in data['corrections']] == [800, 801]
        assert data['correction_range'] == {'start': '2026-11-01 08:00:00', 'end': '2026-11-10 08:06:00'}
        assert all(data['times'][item['bin']][:13] == '2026-11-10 08' for item in data['corrections'])
        # 精确范围之外的校正点不能因为落在同一个时间片就混入。
        scoped = client.get('/api/v1/opc/heatmap', params={
            'face': '40109', 'start': '2026-11-10 08:02:00', 'end': '2026-11-10 08:05:30',
        }).json()
        assert scoped['corrections'] == []
        assert scoped['correction_range'] == data['correction_range']
        db.upsert_minute('40109', '2026-11-10 08:00:00', [30] * 172, [30] * 172)
        after_pressure = client.get('/api/v1/opc/heatmap?face=40109&side=right').json()
        assert after_pressure['end'] == '2026-11-10 08:06:00'
        assert after_pressure['corrections'] == data['corrections']


def test_opc_heatmap_marks_stalled_and_interrupted_bins(tmp_path):
    """/opc/heatmap：整片压力都低于 low_mpa → 停机/无有效读数（不当作 0–5 MPa 白格）；
    整片一个读数都没有 → 未采集区间，供前端提示“中间有洞”。"""
    client, cfg = _client(tmp_path)
    with client:
        db = Db(cfg.db_path)
        n = 172

        def row(values):
            return values + [30.0] * (n - len(values))

        db.upsert_minute("40109", "2026-11-10 08:00:00", row([40.0]), row([40.0]))
        # 08:05 整面读数都是 0（现场停机或网关给 0）
        db.upsert_minute("40109", "2026-11-10 08:05:00", [0.0] * n, [0.0] * n)
        # 08:10 没有任何读数（未采集）
        db.upsert_minute("40109", "2026-11-10 08:15:00", row([42.0]), row([42.0]))

        res = client.get("/api/v1/opc/heatmap?face=40109"
                         "&start=2026-11-10 08:00:00&end=2026-11-10 08:15:00")
        assert res.status_code == 200, res.text
        data = res.json()
        assert data["low_mpa"] == 5.0
        assert [data["times"][i] for i in data["stalled"]] == ["2026-11-10 08:05:00"]
        assert data["interruptions"] == [{"from": 2, "to": 2}]
        # 原始读数仍然回传：前端才知道这一片是被判成“停机”而不是“没采到”
        assert data["values"][1][0] == 0.0


def test_opc_heatmap_bin_grows_with_window_and_caps_at_7_days(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        def get(qs):
            return client.get(f"/api/v1/opc/heatmap?face=40109&{qs}")

        end = "2026-11-10 00:00:00"
        assert get(f"hours=24&end={end}").json()["bin_minutes"] == 5
        assert get(f"hours=72&end={end}").json()["bin_minutes"] == 10
        week = get(f"hours=168&end={end}").json()
        assert week["bin_minutes"] == 20
        assert len(week["times"]) <= 600
        assert get("hours=169").status_code == 422
        assert get("start=2026-11-01 00:00:00&end=2026-11-09 00:00:01").status_code == 422
        assert get("start=2026-11-09 00:00:00&end=2026-11-08 00:00:00").status_code == 422
        empty = get(f"hours=24&end={end}").json()
        assert empty["minute_count"] == 0 and empty["coverage"] == 0
        assert client.get("/api/v1/opc/trend?face=40109").status_code == 404


def test_opc_test_reports_bad_source_without_saving(tmp_path):
    client, cfg = _client(tmp_path)
    with client:
        source = dict(cfg.store.get_face("40109")["source"])
        source["node_id_mode"] = "browse"
        res = client.post("/api/v1/opc/test", json=source)
        assert res.status_code == 200
        assert res.json()["ok"] is False
        assert "node_id_mode" in res.json()["error"]

