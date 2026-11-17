"""四算法通用化：几何推断、模型 meta 校验、动态成员与 onboarding API。"""
from __future__ import annotations

import json

import pandas as pd
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.core import bundle
from yyzj.core.data import load_history_file
from yyzj.server.app import create_app
from yyzj.trainer import __main__ as trainer_main
from yyzj.trainer import core


def test_long_history_infers_geometry(tmp_path):
    path = tmp_path / "long.xlsx"
    rows = []
    for cut in range(1, 9):
        for support in range(1, 6):
            rows.append([cut * 1.0, support * 1.75, 30.0 + cut + support])
    pd.DataFrame(rows, columns=["工作面距离/m", "工作面长度/m", "顶板压力/Mpa"]).to_excel(
        path, index=False)
    table, info = load_history_file(path, n_supports=5)
    assert info.format == "long"
    assert info.n_supports == 5
    assert info.support_spacing_m == 1.75
    assert info.step_m == 1.0
    assert info.face_length_m == 8.75
    assert table.values.shape == (8, 5)
    assert list(table.cut_no) == list(range(1, 9))


def test_bundle_validate_rejects_cross_face(tmp_path):
    cfg = load_test_config(tmp_path, fid="a", n_supports=4)
    version_dir = cfg.models_dir / "v0001"
    version_dir.mkdir(parents=True)
    (version_dir / "rf.joblib").write_bytes(b"x")
    (version_dir / "lstm.keras").write_bytes(b"x")
    meta = {
        "algorithm": "RF_LSTM", "face_id": "b", "n_supports": 4,
        "support_spacing_m": 1.75, "advance_step_m": 0.865, "feature_version": 1,
    }
    (version_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    ok, reason = bundle.validate(cfg.models_dir, "v0001", cfg, "RF_LSTM")
    assert not ok
    assert "工作面" in reason

    meta["face_id"] = "a"
    (version_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert bundle.validate(cfg.models_dir, "v0001", cfg, "RF_LSTM") == (True, "")


def test_pinn_dynamic_members(tmp_path):
    cfg = load_test_config(tmp_path, fid="a", n_supports=4)
    version_dir = cfg.models_dir / "v0001"
    version_dir.mkdir(parents=True)
    for i in range(2):
        (version_dir / f"member_{i}.pt").write_bytes(b"x")
    (version_dir / "scaler.joblib").write_bytes(b"x")
    (version_dir / "meta.json").write_text(json.dumps({
        "algorithm": "PINN", "members": 2, "face_id": "a", "n_supports": 4,
        "support_spacing_m": 1.75, "advance_step_m": 0.865, "feature_version": 1,
    }), encoding="utf-8")
    assert bundle.available(cfg.models_dir, "v0001")
    assert set(bundle.required_files(cfg.models_dir, "v0001")) == {
        "member_0.pt", "member_1.pt", "scaler.joblib", "meta.json"}
    assert bundle.strip(cfg.models_dir, "v0001")
    assert not (version_dir / "member_0.pt").exists()
    assert (version_dir / "meta.json").exists()


def test_face_config_and_onboarding_api(tmp_path):
    cfg = load_test_config(tmp_path, fid="a", n_supports=4)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        assert client.get("/api/v1/faces/a/onboarding").json()["onboarding"] == "draft"
        res = client.put("/api/v1/faces/a/config/train", json={"data": {"lags": 7}})
        assert res.status_code == 200, res.text
        config = client.get("/api/v1/faces/a/config").json()
        assert config["sections"]["train"]["data"]["lags"] == 7
        detail = client.get("/api/v1/faces/a").json()
        assert detail["onboarding"] == "draft"
        assert detail["ready"] is False


def test_bootstrap_job_failure_marks_failed(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="a", n_supports=4)
    store = cfg.store
    job = store.create_job("bootstrap", "a", force=True,
                           params={"algorithms": ["RF_LSTM", "LightGBM"]})
    calls = []

    def fake_prepare(cfg, db, log=print, **kwargs):
        return None

    def fake_run_batch(store, cfg, job, tasks, limiter, *, force=False, threads=1,
                       parallel=True, stop_event=None, log=print):
        results = []
        for task in tasks:
            alg = task["algorithm"]
            calls.append(alg)
            if alg == "LightGBM":
                results.append({"algorithm": alg, "mode": task["mode"], "ok": False,
                                "error": "boom", "message": "boom"})
            else:
                results.append({"algorithm": alg, "mode": task["mode"], "ok": True,
                                "version": f"v-{alg}", "status": "active"})
        return results

    monkeypatch.setattr(core, "prepare_history", fake_prepare)
    monkeypatch.setattr(trainer_main.runner, "run_batch", fake_run_batch)
    trainer_main.run_job(store, cfg, job, "boot-test")
    saved = store.get_job(job["id"])
    assert saved["status"] == "failed"
    assert store.get_face("a")["onboarding"] == "failed"
    assert calls == ["RF_LSTM", "LightGBM"]
