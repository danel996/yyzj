"""迁移与训练触发的回归测试：旧库迁移中断恢复、created_at 两种时间格式。"""
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from yyzj.config import ROOT, load_config
from yyzj.storage.db import Db
from yyzj.trainer import __main__ as trainer_main
from yyzj.trainer import core


# ---------- 迁移 ----------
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
              " DEFAULT 'RF_LSTM', base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT,"
              " mae REAL, baseline_mae REAL, PRIMARY KEY (face_id, target_cut, algorithm))")
    c.execute("INSERT INTO predictions_v2 SELECT face_id, target_cut, 'RF_LSTM', base_cut, model_version,"
              " vals, created_at, mae, baseline_mae FROM predictions")
    c.execute("DROP TABLE predictions")
    c.execute("ROLLBACK")
    c.close()

    db = Db(path)
    with db.conn() as c:
        cols = [r[1] for r in c.execute("PRAGMA table_info(predictions)")]
        total = c.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
        rf = c.execute("SELECT COUNT(*) FROM predictions WHERE algorithm='RF_LSTM'").fetchone()[0]
        leftovers = c.execute("SELECT name FROM sqlite_master WHERE name='predictions_v2'").fetchall()
    assert "algorithm" in cols and total == 10 and rf == 10
    assert not leftovers
    assert list(tmp_path.glob("old.db.bak-*")), "迁移前应有备份"


def test_legacy_algorithm_is_renamed_to_RF_LSTM(tmp_path):
    """旧库里的 rf_lstm 记录在打开数据库时原地改名为 RF_LSTM。"""
    path = tmp_path / "legacy.db"
    c = sqlite3.connect(path)
    c.executescript("""
    CREATE TABLE model_versions (version TEXT PRIMARY KEY, face_id TEXT, status TEXT, mode TEXT, created_at TEXT,
        activated_at TEXT, train_from_cut INTEGER, train_to_cut INTEGER, includes_sim INTEGER, metrics TEXT,
        note TEXT, algorithm TEXT NOT NULL DEFAULT 'rf_lstm');
    CREATE TABLE predictions (face_id TEXT, target_cut INTEGER, algorithm TEXT NOT NULL DEFAULT 'rf_lstm',
        base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT, mae REAL, baseline_mae REAL,
        PRIMARY KEY (face_id, target_cut, algorithm));
    CREATE TABLE train_requests (id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT, requested_by TEXT,
        algorithm TEXT NOT NULL DEFAULT 'rf_lstm', requested_at TEXT, started_at TEXT, finished_at TEXT, message TEXT);
    INSERT INTO model_versions (version, face_id, status, algorithm) VALUES ('v0001', '40109', 'active', 'rf_lstm');
    INSERT INTO predictions (face_id, target_cut, algorithm) VALUES ('40109', 1, 'rf_lstm');
    INSERT INTO train_requests (mode, status, requested_by, algorithm) VALUES ('full', 'done', 'test', 'rf_lstm');
    """)
    c.commit()
    c.close()

    db = Db(path)
    with db.conn() as c:
        for table in ("model_versions", "predictions", "train_requests"):
            assert [r[0] for r in c.execute(f"SELECT algorithm FROM {table}")] == ["RF_LSTM"]
    assert db.active_version("40109")["version"] == "v0001"


# ---------- 训练触发 / 时间格式 ----------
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
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="RF_LSTM") == "full"
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?",
                  (recent, "v9001"))
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="RF_LSTM") == "finetune"


def test_bootstrap_enabled_rebuilds_missing_model_files(tmp_path, monkeypatch):
    """active 版本记录还在、权重目录被清理时，训练器启动应强制重建而不是跳过。"""
    cfg = load_config(ROOT / "config.toml", overrides={
        "paths": {"var_dir": str(tmp_path)},
        "algorithm": {"RF_LSTM": True, "LightGBM": False, "PINN": False, "PB_HGB": False},
    })
    db = Db(cfg.db_path)
    face = cfg.face.id
    db.add_version("v0001", face, "active", "full", 1, 422, False, {})
    db.activate_version(face, "v0001")

    calls = []

    def fake_bootstrap(cfg, db, log=print, force=False, algorithm="RF_LSTM"):
        calls.append((algorithm, force))
        return "v0002"

    monkeypatch.setattr(core, "bootstrap", fake_bootstrap)
    started, skipped = trainer_main.bootstrap_enabled(cfg, db, log=lambda *_: None)
    assert calls == [("RF_LSTM", True)]
    assert started == ["RF_LSTM"] and skipped == []
