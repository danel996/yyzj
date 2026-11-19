"""评估 P2 修复：演示等待期间时钟、算法顺序误报重启、新版本上线冒烟与回滚。"""
from datetime import datetime

from tests._util import face_payload, load_test_config
from yyzj.ingest.opcua.client import OpcUaReader
from yyzj.server.profiles import diff_profiles, profile_from_payload


# ---------- P2-17 mock 等待开始指令期间，演示业务时钟不前进 ----------

def test_demo_clock_does_not_advance_while_waiting(tmp_path):
    cfg = load_test_config(tmp_path, fid="w", n_supports=2)
    reader = OpcUaReader(cfg.source)
    start = datetime(2025, 12, 18, 6, 50, 0)
    reader.configure_demo(start, 750.0, "ns=2;s=demo/cut_index")

    waits = {reader._next_stamp(frozen=True) for _ in range(20)}
    assert waits == {"2025-12-18 06:50:00"}            # 等多久都停在起点，不因等待拉长与历史末刀的间隔
    assert reader._next_stamp() == "2025-12-18 06:50:00"      # 开始后第一读仍是起点
    assert reader._next_stamp() == "2025-12-18 07:02:30"      # 之后每读一次前进 750 s
    assert reader._next_stamp() == "2025-12-18 07:15:00"


# ---------- P2-16 启用算法的顺序不同不算配置变化 ----------

def test_algorithm_order_does_not_require_restart(tmp_path):
    algs = ["RF_LSTM", "LightGBM", "PB_HGB", "PINN"]
    a = profile_from_payload(face_payload(tmp_path, algorithms=algs))
    b = profile_from_payload(face_payload(tmp_path, algorithms=list(reversed(algs))))
    diff = diff_profiles(a, b)
    assert diff["restart_required"] == [] and diff["blocked"] == [] and "algorithms" not in diff["display"]

    c = profile_from_payload(face_payload(tmp_path, algorithms=algs[:3]))
    assert "algorithms" in diff_profiles(a, c)["restart_required"]        # 真正增减算法仍要重启


# ---------- P2-5 新版本上线前冒烟，失败不切换 ----------

def _corrupt_copy(cfg, db, version):
    """复制一个版本并把权重写坏：文件齐全、meta 正常，只有真正加载时才暴露问题。"""
    import shutil
    src = cfg.models_dir / db.active_version(cfg.face.id, "RF_LSTM")["version"]
    dst = cfg.models_dir / version
    shutil.copytree(src, dst)
    (dst / "rf.joblib").write_bytes(b"not a model")
    db.add_version(version, cfg.face.id, "archived", "finetune", 1, 2, False, {})
    return dst


def _cleanup(cfg, db, version):
    import shutil
    db.delete_versions([version])
    shutil.rmtree(cfg.models_dir / version, ignore_errors=True)


def test_smoke_check_passes_for_healthy_and_fails_for_broken(cfg, bootstrapped):
    import pytest
    from yyzj.core.algorithms import smoke_check
    db = bootstrapped
    active = db.active_version(cfg.face.id, "RF_LSTM")["version"]
    smoke_check(cfg, db, "RF_LSTM", active)                      # 健康版本：不抛异常

    broken = _corrupt_copy(cfg, db, "v9100").name
    try:
        with pytest.raises(RuntimeError, match="冒烟预测失败"):
            smoke_check(cfg, db, "RF_LSTM", broken)
        with pytest.raises(RuntimeError, match="版本包校验失败"):
            smoke_check(cfg, db, "RF_LSTM", "v9999")             # 不存在的版本
    finally:
        _cleanup(cfg, db, broken)


def test_manual_activate_rejects_broken_version_and_keeps_old(cfg, bootstrapped):
    from fastapi.testclient import TestClient
    from yyzj.server.app import create_app
    db = bootstrapped
    before = db.active_version(cfg.face.id, "RF_LSTM")["version"]
    broken = _corrupt_copy(cfg, db, "v9101").name
    try:
        with TestClient(create_app(cfg, background=False, store=cfg.store)) as client:
            res = client.post(f"/api/v1/models/{broken}/activate")
            assert res.status_code == 422 and "冒烟失败" in res.json()["detail"]
            assert db.active_version(cfg.face.id, "RF_LSTM")["version"] == before     # 旧版本继续服务
    finally:
        _cleanup(cfg, db, broken)
