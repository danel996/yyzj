"""双算法接入修复项的回归测试：版本包往返、锚点一致性、迁移中断恢复、时间格式等。"""
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from yyzj.config import ROOT, load_config
from yyzj.core import pb_hgb_model as M
from yyzj.core.algorithms import HgbPredictor
from yyzj.core.bundle_hgb import load as load_bundle, save as save_bundle
from yyzj.core.pb_hgb_model import HgbBundle, feature_hash
from yyzj.storage.db import Db
from yyzj.trainer import core


class FakeReg:
    """可 joblib 序列化的最小回归器：只验证版本包读写与形状，不依赖真权重。"""

    def predict(self, X):
        return np.zeros(len(X), dtype=float)


def _bundle(**kw) -> HgbBundle:
    base = dict(reg=FakeReg(), q10=FakeReg(), q90=FakeReg(), Q=0.5,
                burgers={"a": 1.0, "b": 2.0, "c": 0.1}, features=["f1", "f2", "f3"],
                n_supports=4, dwell_min=60.0, warn=0.5)
    base.update(kw)
    return HgbBundle(**base)


def _synthetic_db(tmp_path, n_supports=4, cuts=30, rows_per_cut=20):
    """构造带明确移架边界的 5 分钟数据与 cuts 表（每刀 100 分钟）。"""
    cfg = load_config(ROOT / "config.toml", overrides={
        "paths": {"var_dir": str(tmp_path / "var")},
        "face": {"n_supports": n_supports},
        "hgb": {"hgb_max_iter": 1, "hgb_min_samples_leaf": 5},
    })
    db = Db(cfg.db_path)
    times = pd.date_range("2026-01-01 00:00", periods=cuts * rows_per_cut, freq="5min").values
    A = np.array([[10.0 + (j % rows_per_cut)] * n_supports for j in range(cuts * rows_per_cut)])
    rows = [{"ts": pd.Timestamp(t).strftime("%Y-%m-%d %H:%M:%S"), "channel": ch,
             "values": A[i].tolist()}
            for i, t in enumerate(times) for ch in ("A", "B")]
    db.upsert_p5(cfg.face.id, rows)
    for k in range(cuts):
        db.insert_cut(cfg.face.id, k + 1, 100.0 + (k + 1) * 0.865,
                      pd.Timestamp(times[k * rows_per_cut]).strftime("%Y-%m-%d %H:%M:%S"),
                      A[k * rows_per_cut].tolist(), "sim", "auto_approved", {"ok": True, "issues": []})
    return cfg, db, times


# ---------- M5 / 版本包 ----------
def test_hgb_bundle_roundtrip(tmp_path):
    model = _bundle()
    save_bundle(model, tmp_path, "v9001", {"mode": "full", "train_from_cut": 1, "train_to_cut": 2})
    loaded, meta = load_bundle(tmp_path, "v9001")
    assert meta["algorithm"] == "pb_hgb"
    assert loaded.features == model.features and loaded.horizon_scale == "next_cut"
    assert loaded.Q == pytest.approx(0.5)
    values, lo, hi = loaded.predict(np.zeros((1, 4, 3)), np.zeros((1, 4)))
    assert values.shape == lo.shape == hi.shape == (1, 4)


def test_feature_order_is_checked(tmp_path):
    model = _bundle()
    with pytest.raises(ValueError, match="特征列数"):
        model.predict(np.zeros((1, 4, 2)), np.zeros((1, 4)))

    save_bundle(model, tmp_path, "v9002", {})
    params_path = tmp_path / "v9002" / "params_hgb.json"
    params = json.loads(params_path.read_text(encoding="utf-8"))
    params["features"] = ["f1", "f3", "f2"]          # 列顺序被改动
    params_path.write_text(json.dumps(params), encoding="utf-8")
    with pytest.raises(ValueError, match="特征指纹"):
        load_bundle(tmp_path, "v9002")


def test_horizon_scale_rejected():
    model = _bundle(horizon_scale="5min")
    with pytest.raises(ValueError, match="尺度"):
        model.predict(np.zeros((1, 4, 3)), np.zeros((1, 4)))


def test_feature_hash_stable():
    assert feature_hash(["a", "b"]) == feature_hash(["a", "b"])
    assert feature_hash(["a", "b"]) != feature_hash(["b", "a"])


# ---------- B2 / S7 锚点 ----------
def test_training_and_inference_share_anchor(tmp_path, monkeypatch):
    cfg, db, times = _synthetic_db(tmp_path, cuts=30)
    starts = db.p5_cut_starts(cfg.face.id)
    assert len(starts) == 29                     # 第 1 刀起点 kt=0，不计入
    ds = M.build_dataset(db, cfg, log=lambda *_: None)
    assert int(ds.rows.min()) >= 3
    target_row = int(ds.rows[int(np.where(ds.cut_nos == 5)[0][0])])
    assert target_row == 79                      # 第 5 刀起点前一行

    calls = {}

    def fake(A, B, t, bundle, cfg2):
        calls["rows"] = len(A)
        return np.zeros(A.shape[1]), None, None

    monkeypatch.setattr(M, "predict_next_cut", fake)
    pred = HgbPredictor(cfg=cfg, db=db, model=_bundle(n_supports=4), version="v9001")
    pred.predict_for_cut(4)                      # 预测第 5 刀
    assert pred.anchor == "next_cut"
    assert calls["rows"] - 1 == target_row       # 推理锚点 = 训练锚点

    pred.predict_for_cut(30)                     # 最新一刀还没结束
    assert pred.anchor == "latest"
    assert calls["rows"] == len(times)


def test_negative_index_rejected(tmp_path):
    cfg, db, times = _synthetic_db(tmp_path, cuts=2)
    times_arr, A, B = db.p5_pair(cfg.face.id)
    from pb_hgb import zhijia_5min as z5
    with pytest.raises(ValueError, match=">= 3"):
        z5._state_at(A, B, times_arr, [0])


# ---------- B5 / 迁移 ----------
def _old_db(path: Path, rows: int = 10) -> None:
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE predictions (face_id TEXT, target_cut INTEGER, base_cut INTEGER, model_version TEXT,
        vals TEXT, created_at TEXT, mae REAL, baseline_mae REAL, PRIMARY KEY (face_id, target_cut));
    CREATE TABLE model_versions (version TEXT PRIMARY KEY, face_id TEXT, status TEXT, mode TEXT, created_at TEXT,
        activated_at TEXT, train_from_cut INTEGER, train_to_cut INTEGER, includes_sim INTEGER, metrics TEXT, note TEXT);
    CREATE TABLE train_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT, requested_by TEXT,
        requested_at TEXT, started_at TEXT, finished_at TEXT, message TEXT);
    """)
    for i in range(1, rows + 1):
        c.execute("INSERT INTO predictions VALUES (?,?,?,?,?,?,?,?)",
                  ("40109", i, i - 1, "v0001", "[30.0]", "2026-01-01 00:00:00", None, None))
    c.commit()
    c.close()


def test_migration_survives_interruption(tmp_path):
    path = tmp_path / "old.db"
    _old_db(path)
    # 模拟上次迁移在 DROP 之后、COMMIT 之前中断
    c = sqlite3.connect(path)
    c.isolation_level = None
    c.execute("BEGIN IMMEDIATE")
    c.execute("CREATE TABLE predictions_v2 (face_id TEXT, target_cut INTEGER, algorithm TEXT NOT NULL"
              " DEFAULT 'rf_lstm', base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT,"
              " mae REAL, baseline_mae REAL, PRIMARY KEY (face_id, target_cut, algorithm))")
    c.execute("INSERT INTO predictions_v2 SELECT face_id, target_cut, 'rf_lstm', base_cut, model_version,"
              " vals, created_at, mae, baseline_mae FROM predictions")
    c.execute("DROP TABLE predictions")
    c.execute("ROLLBACK")
    c.close()

    db = Db(path)
    with db.conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(predictions)")]
        total = c.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
        rf = c.execute("SELECT COUNT(*) FROM predictions WHERE algorithm='rf_lstm'").fetchone()[0]
        leftovers = c.execute("SELECT name FROM sqlite_master WHERE name='predictions_v2'").fetchall()
    assert "algorithm" in cols and total == 10 and rf == 10
    assert not leftovers
    assert list(tmp_path.glob("old.db.bak-*")), "迁移前应有备份"


# ---------- S3 / 时间格式 ----------
def test_due_mode_accepts_isoformat_and_space(tmp_path):
    cfg = load_config(ROOT / "config.toml", overrides={"paths": {"var_dir": str(tmp_path / "var")}})
    db = Db(cfg.db_path)
    face = cfg.face.id
    n = cfg.face.n_supports
    for cut in (1, 2, 3):
        db.insert_cut(face, cut, float(cut), f"2026-01-0{cut} 00:00:00", [30.0] * n, "sim",
                      "auto_approved", {"ok": True, "issues": []})
    db.add_version("v9001", face, "active", "full", 1, 2, False, {}, None)
    # 用相对当前的时间，避免写死日期后超过 full_retrain_hours 导致测试随时间失效；
    # 两种格式（ISO 的 T 与空格）都要被 fromisoformat 接受。
    old_full = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S")
    recent = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?",
                  (old_full, "v9001"))
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="rf_lstm") == "full"
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?",
                  (recent, "v9001"))
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="rf_lstm") == "finetune"


# ---------- M1 / conformal_q 配置 ----------
def test_conformal_q_from_config(tmp_path):
    cfg, db, times = _synthetic_db(tmp_path, cuts=70)
    cfg.hgb.conformal_q = 0.42
    cfg.hgb.hgb_max_iter = 1
    ds = M.build_dataset(db, cfg, log=lambda *_: None)
    model, first = M.train_hgb(ds, cfg, holdout=10, log=lambda *_: None)
    assert first == len(ds) - 10
    assert model.Q == pytest.approx(0.42)


# ---------- 训练触发：p5 断档不得反复重试 ----------
def test_due_mode_waits_for_continuous_p5(tmp_path):
    """cuts 表有大量新刀但没有 p5 时，due_mode 不触发训练；train_once 只报等待。"""
    cfg, db, _times = _synthetic_db(tmp_path, cuts=70, rows_per_cut=20)
    cfg.train.holdout_cuts = 30
    cfg.train.train_every_n_cuts = 1
    version = core.bootstrap(cfg, db, log=lambda *_: None, algorithm="pb_hgb")
    assert version
    active = db.active_version(cfg.face.id, "pb_hgb")
    assert active["train_to_cut"] >= 69      # 最后一刀没有下一刀窗口，样本目标到第 69 刀

    # 追加 20 刀：cuts 全写，p5 只写最后一刀（模拟中间断档但“最新时刻”已覆盖）
    start = pd.Timestamp(_times[-1]) + pd.Timedelta(minutes=100)
    n = cfg.face.n_supports
    for k in range(20):
        cut_no = 71 + k
        stamp = start + pd.Timedelta(minutes=100 * k)
        db.insert_cut(cfg.face.id, cut_no, 100.0 + cut_no * 0.865,
                      stamp.strftime("%Y-%m-%d %H:%M:%S"), [10.0] * n, "sim", "auto_approved",
                      {"ok": True, "issues": []})
    last = start + pd.Timedelta(minutes=100 * 19)
    db.upsert_p5(cfg.face.id, [
        {"ts": (last + pd.Timedelta(minutes=5 * j)).strftime("%Y-%m-%d %H:%M:%S"), "channel": ch,
         "values": [10.0 + j] * n} for j in range(12) for ch in ("A", "B")
    ])

    assert core._p5_covers_cuts(db, cfg.face.id)
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="pb_hgb") is None
    with pytest.raises(core.WaitingForData):
        core.train_once(cfg, db, "finetune", False, algorithm="pb_hgb", log=lambda *_: None)


# ---------- M3 / refit 保留校准段 ----------
def test_refit_keeps_holdout_out_of_training(tmp_path):
    cfg, db, times = _synthetic_db(tmp_path, cuts=70)
    ds = M.build_dataset(db, cfg, log=lambda *_: None)
    model, _ = M.train_hgb(ds, cfg, holdout=10, log=lambda *_: None)
    q_before = model.Q
    new = M.refit_hgb(model, ds, cfg, log=lambda *_: None, holdout=10)
    assert new.Q == pytest.approx(q_before)      # 在未参与训练的 10 刀上重算，量级一致
