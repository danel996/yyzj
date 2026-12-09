"""训练上线门槛：web 设置页可配置，worker 训练前读取生效。"""
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app
from yyzj.storage.db import Db
from yyzj.trainer.worker import _apply_runtime_train_settings


def test_settings_api_accepts_train_thresholds(tmp_path):
    cfg = load_test_config(tmp_path)
    with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
        res = client.put("/api/v1/settings", json={"promote_tolerance": 0.05,
                                                   "baseline_margin": 0.01})
        assert res.status_code == 200
        assert res.json()["promote_tolerance"] == 0.05
        assert res.json()["baseline_margin"] == 0.01
        loose = client.put("/api/v1/settings", json={"baseline_margin": -0.1})
        assert loose.status_code == 200
        assert loose.json()["baseline_margin"] == -0.1
        bad = client.put("/api/v1/settings", json={"promote_tolerance": 1.5})
        assert bad.status_code == 422
        assert client.put("/api/v1/settings", json={"baseline_margin": -1.5}).status_code == 422


def test_worker_applies_saved_thresholds(tmp_path):
    cfg = load_test_config(tmp_path)
    fc = cfg.for_face(cfg.face.id)
    db = Db(fc.db_path)
    db.put_settings({"promote_tolerance": 0.08, "baseline_margin": 0.02})
    _apply_runtime_train_settings(fc, db)
    assert fc.train.promote_tolerance == 0.08
    assert fc.train.baseline_margin == 0.02
