"""6 个月无人值守的收尾：每面库结构版本、旧训练任务与日志清理、子进程日志轮转。"""
import logging
import sqlite3
from datetime import datetime, timedelta

import pytest

from tests._util import load_test_config
from yyzj import job_logs, logs
from yyzj.server.processes import rotate_log
from yyzj.storage import db as dbmod
from yyzj.storage.db import Db


# ---------- 每面库结构版本 ----------

def test_new_db_gets_current_version_and_is_not_migrated_again(tmp_path, monkeypatch):
    path = tmp_path / "f.db"
    Db(path)
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == dbmod.DB_SCHEMA_VERSION

    def boom(*args, **kwargs):
        raise AssertionError("已是最新版本，不应再执行迁移")

    monkeypatch.setitem(dbmod.MIGRATIONS, 1, boom)
    Db(path)                                    # trainer 每 5 秒都会构造 Db：必须走快速路径


def test_legacy_db_is_upgraded_once_and_stamped(tmp_path):
    """版本号出现之前的旧库（predictions 没有 algorithm 列）升级后保留数据并打上版本号。"""
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as c:
        c.executescript("""
            CREATE TABLE predictions (face_id TEXT, target_cut INTEGER, base_cut INTEGER, model_version TEXT,
                vals TEXT, created_at TEXT, mae REAL, baseline_mae REAL, PRIMARY KEY (face_id, target_cut));
            INSERT INTO predictions (face_id, target_cut, base_cut, model_version, vals)
                VALUES ('f', 5, 4, 'v0001', '[1.0]');
        """)
    Db(path)
    with sqlite3.connect(path) as c:
        assert c.execute("PRAGMA user_version").fetchone()[0] == dbmod.DB_SCHEMA_VERSION
        cols = {r[1] for r in c.execute("PRAGMA table_info(predictions)").fetchall()}
        assert "algorithm" in cols
        assert c.execute("SELECT target_cut FROM predictions").fetchall() == [(5,)]


def test_db_from_newer_program_is_refused(tmp_path):
    path = tmp_path / "new.db"
    Db(path)
    with sqlite3.connect(path) as c:
        c.execute(f"PRAGMA user_version={dbmod.DB_SCHEMA_VERSION + 1}")
    with pytest.raises(RuntimeError, match="高于程序支持"):
        Db(path)


def test_add_column_tolerates_concurrent_upgrade(tmp_path):
    with sqlite3.connect(tmp_path / "x.db") as c:
        c.execute("CREATE TABLE t (a INTEGER)")
        dbmod._add_column(c, "t", "b TEXT")
        dbmod._add_column(c, "t", "b TEXT")      # 另一个进程刚加过：不报错
        with pytest.raises(sqlite3.OperationalError):
            dbmod._add_column(c, "missing_table", "b TEXT")


# ---------- 训练任务与日志清理 ----------

def _finished_job(store, face, when, status="succeeded"):
    job = store.create_job("train", face, algorithm="RF_LSTM", mode="full")
    store.update_job(job["id"], status=status, finished_at=when)
    return job["id"]


def _touch_artifacts(log_dir, job_id):
    (log_dir / f"{job_id}.log").write_text("x", encoding="utf-8")
    (log_dir / f"{job_id}-RF_LSTM.log").write_text("x", encoding="utf-8")
    (log_dir / str(job_id)).mkdir()
    (log_dir / str(job_id) / f"{job_id}-RF_LSTM.json").write_text("{}", encoding="utf-8")


def test_remove_artifacts_matches_exact_job_id(tmp_path):
    for job_id in (1, 10):
        _touch_artifacts(tmp_path, job_id)
    assert job_logs.remove_job_artifacts(tmp_path, 1) == 3
    assert not (tmp_path / "1.log").exists() and not (tmp_path / "1").exists()
    assert (tmp_path / "10.log").exists() and (tmp_path / "10-RF_LSTM.log").exists()   # 10 号不能被 1 号误删


def test_prune_old_jobs_keeps_recent_and_active(tmp_path):
    cfg = load_test_config(tmp_path)
    store, face = cfg.store, cfg.face.id
    log_dir = tmp_path / "jobs"
    log_dir.mkdir()
    old = (datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d %H:%M:%S")
    recent = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M:%S")
    old_ids = [_finished_job(store, face, old), _finished_job(store, face, old, "failed")]
    recent_id = _finished_job(store, face, recent)
    running = store.create_job("train", face, algorithm="RF_LSTM", mode="full")   # 活动任务永不清理
    for jid in (*old_ids, recent_id, running["id"]):
        _touch_artifacts(log_dir, jid)
    (log_dir / "999.log").write_text("孤儿", encoding="utf-8")                      # 库里没有的任务
    import os, time
    os.utime(log_dir / "999.log", (time.time() - 90 * 86400,) * 2)

    stats = job_logs.prune_job_artifacts(store, log_dir, keep_days=30, keep_latest=2)
    # keep_latest=2 保护最近两个任务（运行中的和 recent），其余过期任务被清理
    assert stats["jobs"] == 2 and stats["orphans"] == 1
    assert store.job_ids() == {recent_id, running["id"]}
    for jid in old_ids:
        assert not (log_dir / f"{jid}.log").exists() and not (log_dir / str(jid)).exists()
    assert (log_dir / f"{recent_id}.log").exists() and (log_dir / f"{running['id']}.log").exists()
    assert not (log_dir / "999.log").exists()


def test_prune_disabled_when_keep_days_is_zero(tmp_path):
    cfg = load_test_config(tmp_path)
    old = (datetime.now() - timedelta(days=500)).strftime("%Y-%m-%d %H:%M:%S")
    _finished_job(cfg.store, cfg.face.id, old)
    assert job_logs.prune_job_artifacts(cfg.store, tmp_path, keep_days=0, keep_latest=0) == {"jobs": 0, "orphans": 0}
    assert len(cfg.store.job_ids()) == 1


# ---------- 日志轮转 ----------

def test_rotate_log_shifts_backups_only_when_large(tmp_path):
    path = tmp_path / "trainer-child.log"
    path.write_bytes(b"a" * 10)
    assert rotate_log(path, max_bytes=100) is False and path.read_bytes() == b"a" * 10
    for tag in (b"1", b"2", b"3", b"4"):          # 连续四次超限：最多保留 3 份备份
        path.write_bytes(tag * 200)
        assert rotate_log(path, max_bytes=100, backups=3) is True
        assert not path.exists()
    assert (tmp_path / "trainer-child.log.1").read_bytes() == b"4" * 200
    assert (tmp_path / "trainer-child.log.3").read_bytes() == b"2" * 200
    assert not (tmp_path / "trainer-child.log.4").exists()


def _fresh_logging(tmp_path, monkeypatch, *, file, no_console):
    root = logging.getLogger()
    saved = list(root.handlers)
    root.handlers = [h for h in root.handlers if not getattr(h, logs._HANDLER_MARK, False)]
    if no_console:
        monkeypatch.setenv(logs.NO_CONSOLE_ENV, "1")
    else:
        monkeypatch.delenv(logs.NO_CONSOLE_ENV, raising=False)
    try:
        logs.setup_logging(tmp_path, "t", file=file)
        added = [h for h in root.handlers if getattr(h, logs._HANDLER_MARK, False)]
        return [type(h).__name__ for h in added]
    finally:
        for h in root.handlers:
            if h not in saved:
                h.close()
        root.handlers = saved


def test_console_handler_skipped_only_for_redirected_trainer(tmp_path, monkeypatch):
    # trainer 守护（有自己的轮转文件、控制台被重定向）：不再写控制台
    assert "StreamHandler" not in _fresh_logging(tmp_path, monkeypatch, file=True, no_console=True)
    # 并行训练 worker（file=False）继承了环境变量，也必须保留控制台输出
    assert "StreamHandler" in _fresh_logging(tmp_path, monkeypatch, file=False, no_console=True)
    # 普通 serve：照常有控制台
    assert "StreamHandler" in _fresh_logging(tmp_path, monkeypatch, file=True, no_console=False)
