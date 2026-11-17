"""中心配置库：零面启动、CRUD、revision、任务与审计。"""
import pytest

from yyzj.config_store import ConfigStore, JobConflict, RevisionConflict
from tests._util import face_payload


def test_empty_store_starts_without_faces(tmp_path):
    store = ConfigStore(tmp_path / "config.db")
    assert store.list_faces() == []
    sections = store.list_global()
    assert sections == {}


def test_face_crud_and_revision(tmp_path):
    store = ConfigStore(tmp_path / "config.db")
    row = store.create_face(face_payload(tmp_path, fid="a", n_supports=4))
    assert row["revision"] == 1 and store.get_face("a")["n_supports"] == 4
    assert row["onboarding"] == "draft" and row["support_spacing_m"] == 1.75
    store.update_face_config("a", "train", {"lags": 7})
    assert store.list_face_config("a")["train"]["lags"] == 7
    store.set_onboarding("a", "ready")
    assert store.get_face("a")["onboarding"] == "ready"
    row["name"] = "renamed"
    updated = store.update_face("a", row, 1)
    assert updated["revision"] == 2 and updated["name"] == "renamed"
    with pytest.raises(RevisionConflict):
        store.update_face("a", row, 1)
    assert store.delete_face("a") is True
    assert store.get_face("a") is None


def test_job_queue_and_conflict(tmp_path):
    store = ConfigStore(tmp_path / "config.db")
    store.create_face(face_payload(tmp_path, fid="a", n_supports=4))
    job = store.create_job("bootstrap", "a", params={"algorithms": ["RF_LSTM"]})
    assert job["status"] == "queued"
    with pytest.raises(JobConflict):
        store.create_job("train", "a", algorithm="RF_LSTM", mode="full")
    store.update_job(job["id"], status="running", boot_id="old")
    assert store.mark_stale_jobs("new") == 1
    assert store.get_job(job["id"])["status"] == "interrupted"


def test_global_config_digest_and_audit(tmp_path):
    store = ConfigStore(tmp_path / "config.db")
    store.ensure_global_defaults({"app": {"opc_mode": "all"}})
    first = store.global_digest()
    store.update_global("app", {"opc_mode": "active"}, 1)
    assert store.global_digest() != first
    with pytest.raises(RevisionConflict):
        store.update_global("app", {"opc_mode": "all"}, 1)
    store.audit("face.create", "a", {"x": 1}, "127.0.0.1")
