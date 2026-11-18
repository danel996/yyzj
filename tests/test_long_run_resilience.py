"""长期运行韧性（评估 P1 必修组）：state 裁剪与备份恢复、trainer 崩溃拉起、训练驳回/失败退避。"""
import json
from datetime import datetime, timedelta

import pytest

from tests._util import load_test_config
from yyzj.config_store import now_text
from yyzj.ingest.recognizer import tracker as tr
from yyzj.server import processes
from yyzj.server.app import _reset_recognizer_state
from yyzj.storage.db import Db
from yyzj.trainer import core
from yyzj.trainer.__main__ import _auto_failure_backoff


# ---------- P1-4 state 裁剪 ----------

def _tracker(path):
    return tr.CutTracker(path, supports=2, advance=1.0, start_cut=1)


def _event(no, delivered):
    return {"相对刀数": no, "推进距离_m": float(no), "进刀时间": f"2026-01-01 00:{no % 60:02d}:00",
            "left": [1.0, 2.0], "right": [1.0, 2.0], "delivered": delivered}


def test_compact_keeps_undelivered_and_recent_delivered(tmp_path):
    t = _tracker(tmp_path / "s.json")
    n = tr.KEEP_DELIVERED_EVENTS + 30
    t.st["events"] = [_event(i, True) for i in range(1, n + 1)]
    t.st["decisions"] = [{"i": i} for i in range(tr.KEEP_DECISIONS + 500)]
    t._delivered = n
    # 识别器新增 2 条未交付候选刀（还没被 take_new_events 取走）
    t.st["events"] += [_event(n + 1, False), _event(n + 2, False)]
    t.st["next_cut_no"], t.st["next_distance_m"] = n + 3, float(n + 3)
    t.save()

    events = t.st["events"]
    assert len(events) == tr.KEEP_DELIVERED_EVENTS + 2
    assert [e["相对刀数"] for e in events[-2:]] == [n + 1, n + 2]
    assert len(t.st["decisions"]) == tr.KEEP_DECISIONS
    assert t.st["decisions"][-1] == {"i": tr.KEEP_DECISIONS + 499}
    # 交付游标随裁剪平移：未交付的两刀仍能被取到，且只取一次
    assert [e["相对刀数"] for e in t.take_new_events()] == [n + 1, n + 2]
    assert t.take_new_events() == []
    assert t.event_count() == n + 2
    assert t.numbering_snapshot()["next_cut_no"] == n + 3

    again = _tracker(tmp_path / "s.json")          # 重启后同样一致
    assert again.event_count() == n + 2 and again.numbering_snapshot()["next_cut_no"] == n + 3


def test_undelivered_events_are_never_trimmed(tmp_path):
    """写库失败等原因留下的未交付刀（重放要用）即使很旧也保留。"""
    t = _tracker(tmp_path / "s.json")
    n = tr.KEEP_DELIVERED_EVENTS + 10
    t.st["events"] = [_event(1, False)] + [_event(i, True) for i in range(2, n + 2)]
    t._delivered = len(t.st["events"])
    t.save()
    assert t.st["events"][0]["相对刀数"] == 1
    assert [e["相对刀数"] for e in t.replayable_events(set())] == [1]


# ---------- P1-5 刷盘、备份与回退 ----------

def test_corrupt_state_falls_back_to_backup(tmp_path):
    path = tmp_path / "s.json"
    t = _tracker(path)
    t.set_anchor(10, 10.0)
    t.set_anchor(11, 11.0)              # 第二次写入：.bak 是 next=10 那一版
    assert tr.backup_path(path).is_file()
    path.write_bytes(b"\x00\x00\x00")    # 模拟断电后主文件被写坏

    again = _tracker(path)
    assert again.state_source == "backup"
    assert again.numbering_snapshot()["next_cut_no"] == 10


def test_missing_main_with_backup_recovers(tmp_path):
    """两次 replace 之间断电：主文件不在、只剩 .bak，也要恢复而不是从头编号。"""
    path = tmp_path / "s.json"
    t = _tracker(path)
    t.set_anchor(20, 20.0)
    t.set_anchor(21, 21.0)
    path.unlink()
    assert _tracker(path).numbering_snapshot()["next_cut_no"] == 20


def test_both_corrupt_raises_instead_of_starting_over(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{坏", encoding="utf-8")
    tr.backup_path(path).write_text("也坏", encoding="utf-8")
    with pytest.raises(ValueError, match="备份都无法读取"):
        _tracker(path)


def test_recognizer_change_also_moves_rolling_backup(tmp_path):
    """换识别器时滚动备份也要清走，否则新识别器会把旧 state 从 .bak 读回来。"""
    path = tmp_path / "s.json"
    t = _tracker(path)
    t.set_anchor(30, 30.0)
    t.set_anchor(31, 31.0)
    moved = _reset_recognizer_state(path)
    assert moved and not path.exists() and not tr.backup_path(path).exists()
    assert json.loads(open(moved, encoding="utf-8").read())["next_cut_no"] == 31
    assert _tracker(path).state_source is None


# ---------- P1-2 trainer 崩溃拉起 ----------

class _FakeChild:
    def __init__(self, pid):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode


def _supervisor(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path)
    sup = processes.ProcessSupervisor(cfg.store, tmp_path, tmp_path / "logs", "boot")
    spawned = []

    def fake_spawn(kind, face_id, argv, log_name):
        child = _FakeChild(1000 + len(spawned))
        spawned.append(child)
        sup._children[(kind, face_id)] = child
        sup.store.upsert_process(kind, face_id, pid=child.pid, status="running",
                                 message="", log_path=None)
        return {}

    monkeypatch.setattr(sup, "_spawn", fake_spawn)
    return cfg, sup, spawned


def test_crashed_trainer_is_detected_and_respawned_with_backoff(tmp_path, monkeypatch):
    cfg, sup, spawned = _supervisor(tmp_path, monkeypatch)
    sup.ensure_trainer()
    job = cfg.store.create_job("train", cfg.face.id, algorithm="RF_LSTM", mode="full")
    cfg.store.update_job(job["id"], status="running")
    assert sup.trainer_running() and sup.watch(now=100.0) is None

    spawned[0].returncode = 3                      # trainer 崩溃
    assert sup.trainer_running() is False          # 不再被配置库里的 running 行骗过
    ev = sup.watch(now=100.0)
    assert ev["event"] == "exited" and ev["retry_in"] == processes.RESPAWN_BASE_SECONDS
    assert cfg.store.get_job(job["id"])["status"] == "interrupted"   # 卡住的任务被回收
    assert sup.watch(now=105.0) is None and len(spawned) == 1        # 退避期内不拉起
    assert sup.watch(now=111.0)["event"] == "respawned" and len(spawned) == 2

    spawned[1].returncode = 1                      # 立刻又崩：退避翻倍
    assert sup.watch(now=112.0)["retry_in"] == processes.RESPAWN_BASE_SECONDS * 2


def test_manually_stopped_trainer_is_not_respawned(tmp_path, monkeypatch):
    _, sup, spawned = _supervisor(tmp_path, monkeypatch)
    sup.ensure_trainer()
    monkeypatch.setattr(sup, "_stop", lambda key, timeout=10.0: sup._children.pop(key, None))
    sup.stop_trainer()
    assert sup.watch(now=1e6) is None and len(spawned) == 1


# ---------- P1-1 训练驳回 / 失败退避 ----------

def _due_db(tmp_path, n_cuts=40):
    cfg = load_test_config(tmp_path)
    db = Db(cfg.db_path)
    face, n = cfg.face.id, cfg.face.n_supports
    for cut in range(1, n_cuts + 1):
        db.insert_cut(face, cut, float(cut), f"2026-01-01 00:{cut % 60:02d}:00", [30.0] * n,
                      "sim", "auto_approved", {"ok": True, "issues": []})
    db.add_version("v0001", face, "active", "full", 1, 5, False, {}, None)
    return cfg, db


def _set_created(db, version, hours_ago):
    stamp = (datetime.now() - timedelta(hours=hours_ago)).strftime("%Y-%m-%d %H:%M:%S")
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?", (stamp, version))


def test_rejection_waits_for_new_data_and_backoff(tmp_path):
    cfg, db = _due_db(tmp_path)
    face, n = cfg.face.id, cfg.face.n_supports
    settings = {"train_every_n_cuts": 30}
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") == "finetune"

    # 刚被驳回：同一批数据（截止第 40 刀）不立即重训
    db.add_version("v0002", face, "rejected", "finetune", 1, 40, False, {}, None)
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") is None
    # 驳回后有新刀，但退避（30 分钟）未到：仍不训练
    db.insert_cut(face, 41, 41.0, "2026-01-01 01:41:00", [30.0] * n, "sim", "auto_approved",
                  {"ok": True, "issues": []})
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") is None
    _set_created(db, "v0002", hours_ago=1)
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") == "finetune"

    # 连续第 2 次驳回：退避翻倍为 60 分钟，45 分钟前驳回的还要再等
    db.add_version("v0003", face, "rejected", "finetune", 1, 41, False, {}, None)
    _set_created(db, "v0003", hours_ago=0.75)
    db.insert_cut(face, 42, 42.0, "2026-01-01 01:42:00", [30.0] * n, "sim", "auto_approved",
                  {"ok": True, "issues": []})
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") is None
    _set_created(db, "v0003", hours_ago=1.1)
    assert core.due_mode(cfg, db, settings, algorithm="RF_LSTM") == "finetune"


def test_retry_wait_is_capped():
    class _C:
        class train:
            retry_backoff_minutes = 30.0
    assert core.retry_wait_seconds(_C, 0) == 0
    assert core.retry_wait_seconds(_C, 1) == 1800
    assert core.retry_wait_seconds(_C, 20) == core.RETRY_BACKOFF_CAP_SECONDS


def test_failed_auto_jobs_back_off(tmp_path):
    cfg = load_test_config(tmp_path)
    store, face = cfg.store, cfg.face.id
    assert _auto_failure_backoff(store, cfg, face) is False

    job = store.create_job("train", face, algorithm="RF_LSTM", mode="finetune", params={"auto": True})
    store.update_job(job["id"], status="failed", finished_at=now_text(), message="内存不足")
    assert _auto_failure_backoff(store, cfg, face) is True         # 刚失败：退避中

    old = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    store.update_job(job["id"], finished_at=old)
    assert _auto_failure_backoff(store, cfg, face) is False        # 30 分钟已过：可以重试

    manual = store.create_job("train", face, algorithm="RF_LSTM", mode="full", params={})
    store.update_job(manual["id"], status="failed", finished_at=now_text())
    assert _auto_failure_backoff(store, cfg, face) is False        # 手动任务失败不触发自动退避
