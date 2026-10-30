"""算法启用开关：config.toml [algorithm] → 后端加载/接口 → 前端可选算法。"""
from fastapi.testclient import TestClient

from yyzj.config import ROOT, load_config
from yyzj.core.algorithms import enabled_algorithms
from yyzj.server.app import create_app


def _cfg(tmp_path, **algorithm):
    return load_config(ROOT / "config.toml", overrides={
        "paths": {"var_dir": str(tmp_path / "var")},
        "algorithm": algorithm,
    })


def test_default_both_enabled():
    # 代码默认值（不读部署配置，避免临时关闭某个算法时测试变红）
    from yyzj.config import AlgorithmCfg

    cfg = AlgorithmCfg()
    assert cfg.rf_lstm is True and cfg.pb_hgb is True
    assert cfg.resolved() == ["rf_lstm", "pb_hgb"]


def test_switches(tmp_path):
    assert enabled_algorithms(_cfg(tmp_path, rf_lstm=True, pb_hgb=False)) == ["rf_lstm"]
    assert enabled_algorithms(_cfg(tmp_path, rf_lstm=False, pb_hgb=True)) == ["pb_hgb"]
    assert enabled_algorithms(_cfg(tmp_path, rf_lstm=False, pb_hgb=False)) == []


def test_api_only_rf_lstm(tmp_path):
    cfg = _cfg(tmp_path, rf_lstm=True, pb_hgb=False)
    with TestClient(create_app(cfg, background=False)) as client:
        st = client.get("/api/v1/status").json()
        assert list(st["algorithms"]) == ["rf_lstm"]
        assert st["settings"]["algorithms"] == ["rf_lstm"]
        # 未启用的算法：不能切换勾选、不能预测、不能提交训练
        assert client.put("/api/v1/settings", json={"algorithms": ["pb_hgb"]}).status_code == 422
        assert client.post("/api/v1/predict?algorithm=pb_hgb", json={"supports": [1]}).status_code == 404
        assert client.post("/api/v1/train", json={"mode": "full", "algorithm": "pb_hgb"}).status_code == 422
        # 已启用的算法仍可查询历史版本（版本管理不受启用开关影响）
        assert client.get("/api/v1/models?algorithm=pb_hgb").status_code == 200


def test_api_only_pb_hgb(tmp_path):
    cfg = _cfg(tmp_path, rf_lstm=False, pb_hgb=True)
    with TestClient(create_app(cfg, background=False)) as client:
        st = client.get("/api/v1/status").json()
        assert list(st["algorithms"]) == ["pb_hgb"]
        assert st["settings"]["algorithms"] == ["pb_hgb"]
        assert client.put("/api/v1/settings", json={"algorithms": ["pb_hgb"]}).status_code == 200
        assert client.put("/api/v1/settings", json={"algorithms": ["rf_lstm"]}).status_code == 422


def test_api_all_disabled(tmp_path):
    cfg = _cfg(tmp_path, rf_lstm=False, pb_hgb=False)
    with TestClient(create_app(cfg, background=False)) as client:
        st = client.get("/api/v1/status").json()
        assert st["algorithms"] == {}
        assert st["settings"]["algorithms"] == []
        assert client.put("/api/v1/settings", json={"algorithms": ["rf_lstm"]}).status_code == 422
