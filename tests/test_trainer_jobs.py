"""trainer 消费 jobs 表（用 fake runner，不真正训练）。"""
from tests._util import load_test_config
from yyzj.trainer import __main__ as trainer_main
from yyzj.trainer import core


def test_bootstrap_job_respects_serial_override(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    store = cfg.store
    job = store.create_job("bootstrap", "40109", force=True,
                           params={"algorithms": ["RF_LSTM", "LightGBM"],
                                   "parallel": False})
    seen = {}

    def fake_prepare(cfg, db, log=print, **kwargs):
        return None

    def fake_run_batch(store, cfg, job, tasks, limiter, *, force=False, threads=1,
                       parallel=True, stop_event=None, log=print):
        seen["parallel"] = parallel
        return [{"algorithm": t["algorithm"], "mode": t["mode"], "ok": True,
                 "version": "v0001", "status": "active"} for t in tasks]

    monkeypatch.setattr(core, "prepare_history", fake_prepare)
    monkeypatch.setattr(trainer_main.runner, "run_batch", fake_run_batch)
    trainer_main.run_job(store, cfg, job, "boot-test")

    assert seen["parallel"] is False
    assert store.get_job(job["id"])["status"] == "succeeded"


def test_bootstrap_job_cancel_marks_cancelled(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    store = cfg.store
    job = store.create_job("bootstrap", "40109", force=True,
                           params={"algorithms": ["RF_LSTM"]})

    def fake_prepare(cfg, db, log=print, **kwargs):
        from yyzj.core.cancel import Cancelled
        raise Cancelled("用户取消")

    monkeypatch.setattr(core, "prepare_history", fake_prepare)
    trainer_main.run_job(store, cfg, job, "boot-test")
    saved = store.get_job(job["id"])
    assert saved["status"] == "cancelled"
    assert store.get_face("40109")["onboarding"] == "failed"


def test_bootstrap_job_progress_and_success(tmp_path, monkeypatch):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=172)
    store = cfg.store
    job = store.create_job("bootstrap", "40109", force=True,
                           params={"algorithms": ["RF_LSTM", "LightGBM"]})
    calls = []

    def fake_prepare(cfg, db, log=print, **kwargs):
        return None

    def fake_run_batch(store, cfg, job, tasks, limiter, *, force=False, threads=1,
                       parallel=True, stop_event=None, log=print):
        from yyzj.storage.db import Db
        db = Db(cfg.db_path)
        results = []
        for task in tasks:
            alg = task["algorithm"]
            calls.append(alg)
            version = f"v-{alg}"
            db.add_version(version, "40109", "candidate", "full", 1, 2, False, {},
                           algorithm=alg)
            db.activate_version("40109", version)
            results.append({"algorithm": alg, "mode": task["mode"], "ok": True,
                            "version": version, "status": "active"})
        return results

    monkeypatch.setattr(core, "prepare_history", fake_prepare)
    monkeypatch.setattr(trainer_main.runner, "run_batch", fake_run_batch)
    trainer_main.run_job(store, cfg, job, "boot-test")

    saved = store.get_job(job["id"])
    assert saved["status"] == "succeeded"
    assert saved["progress"] == 1.0
    assert calls == ["RF_LSTM", "LightGBM"]
    assert store.get_face("40109")["onboarding"] == "ready"
