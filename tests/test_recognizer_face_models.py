"""识别模型按面管理：内置解析、配置迁移、支架数警告、数据集划分。"""
from __future__ import annotations

import importlib
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from tests._util import load_test_config
from yyzj.config import SourceCfg
from yyzj.config_store import ConfigStore
from yyzj.core import bundle
from yyzj.ingest.recognizer import registry
from yyzj.ingest.recognizer import plugins
from yyzj.server import profiles
from yyzj.storage.db import Db

build_dataset = importlib.import_module("recognizers.40180-20261108.dataset").build_dataset


def test_builtin_model_resolves_for_new_face(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=172)
    path, meta, source = registry.resolve_model(cfg, None)
    assert source == "builtin"
    assert path == registry.builtin_model_path()
    assert path.is_file()
    assert meta["face"] == "40180"
    assert meta["n_supports"] == 221


def test_face_active_version_used_when_complete(tmp_path):
    cfg = load_test_config(tmp_path)
    db = Db(cfg.db_path)
    model_dir = registry.version_dir(cfg, "v0001")
    model_dir.mkdir(parents=True)
    (model_dir / registry.VERSION_MODEL_NAME).write_bytes(b"x")
    (model_dir / registry.VERSION_META_NAME).write_text(
        json.dumps({"face": cfg.face.id, "n_supports": cfg.face.n_supports}),
        encoding="utf-8")
    db.set_recognizer_active("v0001")

    path, meta, source = registry.resolve_model(cfg, db)
    assert source == "face"
    assert path == model_dir / registry.VERSION_MODEL_NAME
    assert meta["face"] == cfg.face.id


def test_incomplete_face_version_falls_back_to_builtin(tmp_path, caplog):
    cfg = load_test_config(tmp_path)
    db = Db(cfg.db_path)
    db.set_recognizer_active("v0099")
    path, _, source = registry.resolve_model(cfg, db)
    assert source == "builtin"
    assert path == registry.builtin_model_path()


def test_list_faces_returns_support_warning(tmp_path):
    cfg = load_test_config(tmp_path, n_supports=172)
    rows = profiles.list_faces(cfg, cfg.store)
    assert rows[0]["recognizer"]["warning"]
    assert "221" in rows[0]["recognizer"]["warning"]
    assert "172" in rows[0]["recognizer"]["warning"]
    assert rows[0]["model_ready"] is True


def test_config_store_migrates_old_recognizer_model(tmp_path):
    store = ConfigStore(tmp_path / "config" / "yyzj.db")
    payload = {
        "id": "oldface", "name": "old", "n_supports": 172, "step_m": 0.865,
        "source": {"type": "opcua", "url": "opc.tcp://127.0.0.1:1",
                   "index_start": 1, "index_end": 172},
        "recognizer": {"model": "models/old/pressure_activity_model.joblib",
                       "state": str(tmp_path / "state.json")},
    }
    store.create_face(payload)
    # 重新打开触发启动迁移
    reopened = ConfigStore(store.path)
    recognizer = reopened.get_face("oldface")["recognizer"]
    assert "model" not in recognizer
    with reopened.conn() as conn:
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit_log WHERE face_id='oldface'").fetchall()]
    assert "face.migrate_recognizer" in actions


def test_minutes_keep_days_default_is_90():
    from yyzj.ingest.opcua import loop

    assert SourceCfg().minutes_keep_days == 90
    assert loop.DEFAULT_MINUTES_KEEP_DAYS == 90


class _FakeDb:
    def __init__(self, cuts, minutes):
        self.cuts = cuts
        self.minutes = minutes

    def get_numbering(self, face_id):
        return {"face_id": face_id, "confirmed_until_cut": 0, "numbering_confirmed": 1}

    def list_cuts(self, face_id, from_cut=None, to_cut=None, status=None, limit=500, desc=False):
        return list(self.cuts)

    def list_minutes(self, face_id, start=None, end=None, limit=20000):
        return list(self.minutes)

    def max_cut(self, face_id):
        return max((c["cut_no"] for c in self.cuts), default=0)


def test_dataset_marks_positive_ignored_negative_and_anchor_jump():
    base = datetime(2026, 1, 1, 0, 0)
    left = [20.0] * 10
    minutes = [{"minute": (base + timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M:%S"),
                "left": left, "right": left} for i in range(61)]
    cuts = []
    for cut_no, tick in ((1, 10), (2, 20), (4, 30)):
        cuts.append({"cut_no": cut_no,
                     "cut_time": (base + timedelta(minutes=5 * tick)).strftime("%Y-%m-%d %H:%M:%S")})
    cfg = SimpleNamespace(
        face=SimpleNamespace(id="f", n_supports=10),
        recognizer=SimpleNamespace(
            decision_minutes=5, pressure_min=0.0, pressure_max=85.0, fill_value=30.0,
            maintenance_start_hour=0, maintenance_end_hour=0, valid_ratio_min=0.8,
        ),
    )
    data = build_dataset(cfg, _FakeDb(cuts, minutes), warmup_bins=3)
    assert data.positives == 3
    # 正例前后各 2 个窗口 + 最后确认刀之后的窗口都不参与训练
    assert data.stats["ignored"] >= 15
    assert data.stats["excluded_anchor"] == 5
    # 只把“第一刀确认之后、最后一刀确认之前”的窗口当负例
    assert data.negatives == 5


def test_prediction_bundle_never_touches_recognizer_subdir(tmp_path):
    md = tmp_path / "models"
    target = md / "recognizer" / "v0001"
    target.mkdir(parents=True)
    (target / "model.joblib").write_bytes(b"keep")
    assert bundle.strip(md, "recognizer") is False
    assert bundle.available(md, "recognizer") is False
    bundle.remove(md, "recognizer")
    assert (target / "model.joblib").is_file()


def test_recognizer_training_creates_candidate_and_activation(tmp_path):
    from types import SimpleNamespace

    from yyzj.config import RecognizerCfg, RecognizerTrainCfg
    recognizer_train = plugins.trainer("40180-20261108")

    db = Db(tmp_path / "face.db")
    base = datetime(2026, 1, 1)
    left = [20.0] * 10
    for i in range(121):
        moment = (base + timedelta(minutes=5 * i)).strftime("%Y-%m-%d %H:%M:%S")
        db.upsert_minute("f", moment, left, left)
    for cut_no, tick in ((1, 45), (2, 55), (3, 65)):
        moment = (base + timedelta(minutes=5 * tick)).strftime("%Y-%m-%d %H:%M:%S")
        db.insert_cut("f", cut_no, cut_no * 0.865, moment, left, "history",
                      "auto_approved", {})
    db.set_numbering("f", numbering_confirmed=1)
    rec = RecognizerCfg(state=str(tmp_path / "state.json"))
    rec.maintenance_start_hour = 0
    rec.maintenance_end_hour = 0
    cfg = SimpleNamespace(
        face=SimpleNamespace(id="f", n_supports=10, step_m=0.865),
        recognizer=rec,
        recognizer_train=RecognizerTrainCfg(
            min_cuts=3, min_days=1, warn_below_cuts=100, holdout_ratio=0.3,
            n_estimators=10, max_depth=4, keep_versions=2),
        models_dir=tmp_path / "models",
    )
    result = recognizer_train.train_recognizer(cfg, db, force=True, log=lambda *_: None)
    version = result["version"]
    assert registry.version_complete(cfg, version)
    status = recognizer_train.status(cfg, db)
    assert status["current"]["source"] == "builtin"
    assert status["versions"][0]["status"] == "candidate"

    recognizer_train.activate(cfg, db, version)
    assert registry.resolve_model(cfg, db)[2] == "face"
    assert recognizer_train.status(cfg, db)["current"]["version"] == version

    recognizer_train.deactivate(cfg, db)
    assert registry.resolve_model(cfg, db)[2] == "builtin"
