"""并行训练基础组件的并发正确性测试。"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from tests._util import DEFAULT_HISTORY, load_test_config
from yyzj.config_store import ConfigStore
from yyzj.storage.db import Db
from yyzj.trainer import runner


def test_next_version_is_atomic(tmp_path):
    db = Db(tmp_path / "face.db")

    with ThreadPoolExecutor(max_workers=8) as pool:
        versions = list(pool.map(lambda _: db.next_version(), range(24)))

    assert len(set(versions)) == 24
    assert sorted(versions) == [f"v{i:04d}" for i in range(1, 25)]


def test_next_version_continues_existing_history(tmp_path):
    db = Db(tmp_path / "face.db")
    db.add_version("v0007", "f", "rejected", "full", 1, 2, False, {})
    assert db.next_version() == "v0008"


def test_claim_next_job_is_atomic(tmp_path):
    store = ConfigStore(tmp_path / "config.db")
    for face in ("a", "b", "c", "d"):
        store.create_job("train", face, algorithm="RF_LSTM", mode="finetune")

    claimed: list[int] = []
    lock = threading.Lock()

    def worker():
        while True:
            job = store.claim_next_job("test-boot")
            if job is None:
                return
            with lock:
                claimed.append(job["id"])

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed) == 4
    assert len(set(claimed)) == 4
    assert all(j["status"] == "running" for j in store.list_jobs(limit=20))


def test_slot_limiter_never_exceeds_limit(tmp_path):
    limiter = runner.SlotLimiter(2)
    active = 0
    peak = 0
    lock = threading.Lock()

    def work(_):
        nonlocal active, peak
        assert limiter.acquire()
        try:
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.03)
        finally:
            with lock:
                active -= 1
            limiter.release()

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, range(12)))

    assert peak <= 2
    assert limiter.active == 0


def test_prepare_history_requires_uploaded_history(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    db = Db(cfg.db_path)
    calls = []

    def fake_import(cfg, db, log=print, **kwargs):
        calls.append(1)
        return {"cut_count": 1}

    monkeypatch.setattr("yyzj.trainer.core._import_history", fake_import)
    from yyzj.trainer import core

    # 新流程：历史由上传接口写入；bootstrap 不再负责首次导入，空库直接报明确错误。
    with pytest.raises(ValueError, match="导入历史数据"):
        core.prepare_history(cfg, db, log=print)
    assert calls == []

    # 已有数据（这里用真实写入一条，避免依赖导入）后是 no-op，不碰 xlsx。
    db.insert_cut("40109", 1, 1.0, "2026-01-01 00:00:00", [30.0] * 172,
                  "history", "auto_approved", {"ok": True}, [])
    assert core.prepare_history(cfg, db, log=print) is None
    assert calls == []

    # 运维后门：--reimport 仍然走文件导入路径。
    history = Path(DEFAULT_HISTORY)
    core.prepare_history(cfg, db, log=print, reimport=True, path=str(history))
    assert len(calls) == 1


def test_task_batch_parsing(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    from yyzj.trainer.__main__ import _tasks_for_job
    fc = cfg.for_face("40109")
    job = {"kind": "train", "algorithm": "LightGBM", "mode": "finetune",
           "params": {"algorithms": [
               {"algorithm": "RF_LSTM", "mode": "full"},
               {"algorithm": "LightGBM", "mode": "finetune"},
           ]}}
    assert _tasks_for_job(job, fc) == [
        {"algorithm": "RF_LSTM", "mode": "full"},
        {"algorithm": "LightGBM", "mode": "finetune"},
    ]
    legacy = {"kind": "train", "algorithm": "PINN", "mode": "finetune", "params": {}}
    assert _tasks_for_job(legacy, fc) == [{"algorithm": "PINN", "mode": "finetune"}]


def test_parallel_plan_adapts_to_cpu_and_memory(monkeypatch):
    from yyzj.config import Config
    cfg = Config()
    cfg.train.max_parallel_algorithms = 8
    cfg.train.max_parallel_jobs = 2
    cfg.train.parallel_adaptive = True
    monkeypatch.setattr(runner.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(runner, "available_memory_mb", lambda: 4096)
    monkeypatch.setattr(runner, "WORKER_MEMORY_MB", 1200)
    effective, threads = runner.parallel_plan(cfg)
    assert effective == 2
    assert threads == 4


def test_parallel_mode_falls_back_to_face_config(tmp_path):
    cfg = load_test_config(tmp_path, fid="a", n_supports=6)
    from yyzj.trainer.__main__ import _parallel_for_job
    fc = cfg.for_face("a")
    fc.train.parallel_training = False
    assert _parallel_for_job({"params": {}}, fc) is False
    assert _parallel_for_job({"params": {"parallel": True}}, fc) is True


def test_run_batch_serial_runs_tasks_in_order(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="a", n_supports=6)
    store = cfg.store
    job = store.create_job("train", "a", algorithm="RF_LSTM", mode="finetune",
                           params={"algorithms": ["RF_LSTM", "LightGBM"]})
    calls = []

    def fake_run_one(store, cfg, job, task, limiter, **kwargs):
        calls.append(task["algorithm"])
        return {"algorithm": task["algorithm"], "mode": task["mode"], "ok": True,
                "version": "v0001", "status": "active"}

    monkeypatch.setattr(runner, "_run_one", fake_run_one)
    tasks = [{"algorithm": "RF_LSTM", "mode": "finetune"},
             {"algorithm": "LightGBM", "mode": "finetune"}]
    result = runner.run_batch(store, cfg.for_face("a"), job, tasks,
                              runner.SlotLimiter(4), parallel=False,
                              log=lambda *_: None)
    assert calls == ["RF_LSTM", "LightGBM"]
    assert [r["algorithm"] for r in result] == ["RF_LSTM", "LightGBM"]


def test_auto_enqueue_batches_all_due_algorithms(tmp_path):
    cfg = load_test_config(tmp_path, fid="a", n_supports=6,
                           algorithms=["RF_LSTM", "LightGBM"])
    store = cfg.store
    db = Db(cfg.for_face("a").db_path)
    for alg in ("RF_LSTM", "LightGBM"):
        version = f"v-{alg}"
        db.add_version(version, "a", "active", "full", 1, 1, False, {},
                       algorithm=alg)
        db.activate_version("a", version)
    for cut_no in range(2, 32):
        db.insert_cut("a", cut_no, float(cut_no) * 0.865,
                      f"2026-01-01 {cut_no % 24:02d}:00:00", [30.0] * 6,
                      "real", "auto_approved", {"ok": True}, [])

    from yyzj.trainer.__main__ import _auto_enqueue
    _auto_enqueue(store, cfg, log=lambda *_: None)
    jobs = store.list_jobs(face_id="a", kind="train", limit=5)
    assert len(jobs) == 1
    algorithms = jobs[0]["params"]["algorithms"]
    assert {t["algorithm"] for t in algorithms} == {"RF_LSTM", "LightGBM"}
    assert all(t["mode"] == "finetune" for t in algorithms)


def test_trainer_children_avoid_python_m():
    """Nuitka pyd loader has no get_code(); python -m yyzj.trainer dies in deploy."""
    for rel in ("yyzj/trainer/runner.py", "yyzj/server/processes.py"):
        text = (Path(__file__).resolve().parent.parent / rel).read_text(encoding="utf-8")
        assert '"-m", "yyzj.trainer"' not in text
        assert '"-c",' in text
        assert "from yyzj.trainer.__main__ import main" in text

