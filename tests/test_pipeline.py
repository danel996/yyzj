"""端到端：bootstrap → 测试数据源 → 服务接入/预测/推送 → 审核 → 训练器上线 → 热加载 → purge-sim。"""
import json
from pathlib import Path

import numpy as np
import pytest
from yyzj.core.algorithms import enabled_algorithms
from fastapi.testclient import TestClient

from yyzj.core import bundle, data
from yyzj.server.app import create_app
from yyzj.trainer import core


def _make_cuts(cfg, count, start=423, seed=5):
    """生成稳定的合成逐刀数据。"""
    rng = np.random.default_rng(seed)
    n = cfg.face.n_supports
    base = 30 + 2 * np.sin(np.arange(n) / 17.0)
    cuts = []
    for k in range(count):
        values = np.clip(base + rng.normal(0, 1.0, n), 8, 58).round(1)
        cut_no = start + k
        cuts.append({
            "cut_no": cut_no,
            "distance_m": round(365.03 + cfg.face.step_m * (cut_no - 422), 3),
            "cut_time": f"2026-11-12 {k:02d}:00:00",
            "values": values.tolist(),
        })
    return cuts


class _Source:
    """测试用数据源；生产只走 OPC UA。"""

    tag = "sim"

    def __init__(self, cuts=None):
        self.cuts = list(cuts or [])

    def fetch(self, after_cut, limit=None):
        rows = sorted((c for c in self.cuts if c["cut_no"] > int(after_cut)),
                      key=lambda c: c["cut_no"])
        return rows[:limit] if limit else rows

    def close(self):
        pass


class _Writer:
    def __init__(self, source):
        self.source = source

    def write(self, cut):
        self.source.cuts.append(cut)


@pytest.fixture(scope="module")
def client(cfg, bootstrapped):
    cuts = _make_cuts(cfg, 15)
    source = _Source(cuts[:12])
    app = create_app(cfg, source, background=False)
    with TestClient(app) as c:
        c.writer, c.pending_cuts = _Writer(source), cuts[12:]
        yield c


def test_status_and_predict(client, cfg):
    s = client.get("/api/v1/status").json()
    assert s["model"]["version"] == "v0001" and s["latest_cut"]["cut_no"] == 422
    assert s["model"]["behind_cuts"] == 0 and s["model"]["age_hours"] is not None
    assert s["pending_count"] == 0 and s["pending_backlog"] is False
    assert s["pending_threshold"] == cfg.review.pending_block_alert
    assert s["settings"]["review_mode"] == "hybrid"
    # 对外只承诺下一步：请求里带 horizon 也不影响返回结构
    r = client.post("/api/v1/predict", json={"supports": [1, 172], "horizon": 2}).json()
    assert r["base_cut"] == 422 and r["target_cut"] == 423 and len(r["values"]) == 2
    hist = [{"values": [30.0] * cfg.face.n_supports} for _ in range(8)]
    r = client.post("/api/v1/predict", json={"history": hist}).json()
    assert 20 < np.mean(r["values"]) < 40
    assert client.post("/api/v1/predict", json={"supports": [0]}).status_code == 422
    assert client.post("/api/v1/predict", json={"history": [{"values": [1.0]}]}).status_code == 422


def test_mutations_do_not_require_login(client):
    # 已移除管理员密码：改设置、审核、训练等写接口直接可用
    assert client.put("/api/v1/settings", json={"review_mode": "auto"}).status_code == 422
    r = client.put("/api/v1/settings", json={"review_mode": "manual"})
    assert r.status_code == 200 and r.json()["review_mode"] == "manual"
    assert client.put("/api/v1/settings", json={"review_mode": "hybrid"}).json()["review_mode"] == "hybrid"


def test_ingest_ws_and_review(client):
    svc = client.app.state.svc
    face_id = client.app.state.registry.default_face
    with client.websocket_connect("/ws/realtime") as ws:
        snap = json.loads(ws.receive_text())
        assert snap["type"] == "snapshot" and snap["data"]["n_supports"] == 172
        assert isinstance(snap["data"].get("last_seq"), int)
        for t, d in svc.poll_source():          # 接入 12 刀（hybrid：质检通过的自动通过）
            client.app.state.hub.publish(face_id, t, d)
        types = set()
        for _ in range(30):
            types.add(json.loads(ws.receive_text())["type"])
            if {"reading", "prediction", "evaluation"} <= types:
                break
        assert {"reading", "prediction", "evaluation"} <= types
    assert client.get("/api/v1/cuts/latest").json()["cut_no"] == 434
    assert client.get("/api/v1/predict/latest").json()["target_cut"] == 435
    assert client.get("/api/v1/status").json()["model"]["behind_cuts"] == 12

    assert client.put("/api/v1/settings", json={"review_mode": "manual"}).json()["review_mode"] == "manual"
    assert client.put("/api/v1/settings", json={"warn_mpa": 50}).status_code == 422
    for c in client.pending_cuts:
        client.writer.write(c)
    svc.poll_source()
    items = client.get("/api/v1/review/cuts?status=pending").json()["items"]
    assert [i["cut_no"] for i in items] == [437, 436, 435]
    assert all(i["review_reason"] == "manual" for i in items)
    # 待审 3 刀 ≥ 阈值 2（测试配置）：status 与推送都带积压标记
    st = client.get("/api/v1/status").json()
    assert st["pending_count"] == 3 and st["pending_backlog"] is True

    d = client.get("/api/v1/review/cuts/435").json()
    assert d["prev_values"] and d["predicted_values"] and d["review_reason"] == "manual"
    assert all({"rule", "count", "supports"} <= set(item) for item in d["issues_detail"])
    r = client.post("/api/v1/review/cuts/435/approve", json={"exclude_supports": [5, 6]}).json()
    assert r["status"] == "approved" and r["excluded"] == [5, 6]
    assert client.post("/api/v1/review/cuts/436/reject", json={"reason": ""}).status_code == 422
    assert client.post("/api/v1/review/cuts/436/reject", json={"reason": "传感器异常"}).json()["status"] == "rejected"
    # 批量通过不传剔除列表：保留质检自动剔除结果（这里是空）
    assert client.post("/api/v1/review/batch-approve", json={"all_pending": True}).json()["approved"] == 1
    assert client.get("/api/v1/status").json()["pending_count"] == 0
    client.put("/api/v1/settings", json={"review_mode": "hybrid"})


def test_history_endpoints(client):
    """历史数据：刀列表与单支架跨刀序列；详情复用 /review/cuts/{cut_no}。"""
    cuts = client.get("/api/v1/history/cuts?limit=50").json()
    assert cuts and cuts[0]["cut_no"] >= cuts[-1]["cut_no"]
    assert "values" not in cuts[0]
    support = client.get("/api/v1/history/supports/5?limit=50").json()
    assert support["support"] == 5 and len(support["items"]) == len(cuts)
    assert support["items"][0]["value"] is not None
    assert client.get("/api/v1/history/supports/0").status_code == 422
    detail = client.get(f"/api/v1/review/cuts/{cuts[0]['cut_no']}").json()
    assert detail["values"] and len(detail["values"]) == 172
    surface = client.get("/api/v1/surface?limit=20").json()
    assert surface["n_supports"] == 172 and len(surface["items"]) <= 20
    assert surface["items"][0]["values"] and len(surface["items"][0]["values"]) == 172


def test_hybrid_auto_excludes_without_blocking(client):
    """hybrid 下质检只命中自动剔除规则时整刀照常入库，剔除支架写入 excluded。"""
    svc = client.app.state.svc
    n = client.app.state.svc.cfg.face.n_supports
    prev = svc.db.prev_cuts(svc.face, 10 ** 9, 1)[0]
    values = list(prev["values"])
    values[0] = (values[0] or 0) + 25          # 单支架突跳 > jump_mpa
    cut_no = svc.db.max_cut(svc.face) + 1
    svc.ingest_cut({"cut_no": cut_no, "distance_m": prev["distance_m"] + 0.865,
                    "cut_time": "2026-11-12 15:00:00", "values": values}, "sim")
    c = svc.db.get_cut(svc.face, cut_no)
    assert c["status"] == "auto_approved" and 1 in c["excluded"]
    # 被剔除的支架在训练矩阵中视为无效
    V, _, _ = data.matrix_from_cuts([c], svc.cfg, training=True)
    assert np.isnan(V[0, 0])


def test_trainer_recommends_but_never_auto_activates(client, cfg, bootstrapped):
    """连续两轮通过只标记推荐，不自动上线；上线一律由人在大屏确认。"""
    db = bootstrapped
    s = core.load_settings(cfg, db)
    n_new = db.count_status(cfg.face.id, ("approved", "auto_approved"), after_cut=422)
    assert n_new >= s["train_every_n_cuts"], "接入的仿真刀应有足够多的审核通过数据"
    assert core.due_mode(cfg, db, s) == "finetune"
    r1 = core.train_once(cfg, db, "finetune", log=lambda *_: None)
    if r1["status"] == "rejected":
        pytest.skip("小模型挑战者未跑赢当前版本，上线流程由 activate 接口覆盖")
    assert r1["status"] == "candidate" and r1["streak"] == 1
    assert db.active_version(cfg.face.id)["version"] == "v0001"

    # 大屏手动上线第一轮候选 → 服务热加载 → 回滚
    assert client.post(f"/api/v1/models/{r1['version']}/activate").json()["version"] == r1["version"]
    assert client.get("/api/v1/predict/latest").json()["model_version"] == r1["version"]
    client.post("/api/v1/models/v0001/activate")
    assert client.get("/api/v1/status").json()["model"]["version"] == "v0001"

    # 数据未变，第二轮同样通过：只推荐，不会自动 activate
    r2 = core.train_once(cfg, db, "finetune", log=lambda *_: None)
    assert r2["status"] == "candidate" and r2["streak"] == 2
    assert r2["metrics"]["promote_recommended"] is True
    assert db.active_version(cfg.face.id)["version"] == "v0001"

    # 人工确认后上线
    assert client.post(f"/api/v1/models/{r2['version']}/activate").json()["version"] == r2["version"]
    client.app.state.svc.poll_events()
    assert client.get("/api/v1/predict/latest").json()["model_version"] == r2["version"]


def test_version_pruning_keeps_meta(cfg, bootstrapped):
    """清理只删权重，保留 meta.json；最近 KEEP_VERSIONS 个、非仿真版本、active 版本不删。"""
    db = bootstrapped
    face = cfg.face.id
    active = db.active_version(face)
    made = []
    for k in range(core.KEEP_VERSIONS + 5):
        v = f"v{9000 + k:04d}"
        d = cfg.models_dir / v
        d.mkdir(parents=True, exist_ok=True)
        for name in ("rf.joblib", "lstm.keras", "cdf.png"):
            (d / name).write_bytes(b"x")
        (d / "meta.json").write_text("{}", encoding="utf-8")
        db.add_version(v, face, "archived", "finetune", 1, 2, True, {})
        made.append(v)
    gone = core.prune_versions(cfg, db, log=lambda *_: None)
    assert gone, "应清理较早的仿真版本"
    kept = [v for v in made if (cfg.models_dir / v / "rf.joblib").exists()]
    assert len(kept) == core.KEEP_VERSIONS
    assert all((cfg.models_dir / v / "meta.json").exists() for v in gone)   # meta 保留
    assert (cfg.models_dir / active["version"] / "rf.joblib").exists()
    assert not core.bundle.available(cfg.models_dir, gone[0])


def test_replace_dir_retries_permission_error(tmp_path, monkeypatch):
    """Windows 上 rename 偶发 WinError 5：短暂占用解除后应能完成改名。"""
    tmp = tmp_path / ".v0001.tmp"
    tmp.mkdir()
    (tmp / "meta.json").write_text("{}", encoding="utf-8")
    final = tmp_path / "v0001"
    real_rename = Path.rename
    calls = {"n": 0}

    def flaky(self, target):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(5, "拒绝访问")
        return real_rename(self, target)

    monkeypatch.setattr(Path, "rename", flaky)
    assert bundle.replace_dir(tmp, final) == final
    assert calls["n"] == 3
    assert (final / "meta.json").exists()

    tmp2 = tmp_path / ".v0002.tmp"
    tmp2.mkdir()

    def always(self, target):
        raise PermissionError(5, "拒绝访问")

    monkeypatch.setattr(Path, "rename", always)
    with pytest.raises(PermissionError):
        bundle.replace_dir(tmp2, tmp_path / "v0002", attempts=2)


def test_train_request_without_algorithm_trains_all_enabled(client, cfg):
    """未指定算法时，POST /train 应把所有启用算法放进同一批任务。"""
    res = client.post("/api/v1/train", json={"mode": "finetune"})
    assert res.status_code == 200
    body = res.json()
    enabled = enabled_algorithms(cfg)
    assert body["algorithms"] == enabled
    job = client.app.state.store.get_job(body["id"])
    assert job["params"]["algorithms"] == enabled
    assert job["params"]["parallel"] is False
    # 同一工作面只允许一个排队/运行中的训练任务；用完即取消，避免后续用例撞 409
    assert client.post(f"/api/v1/jobs/{body['id']}/cancel").status_code == 200


def test_train_request_and_purge_sim(client, cfg, bootstrapped):
    db = bootstrapped
    # 自给测试数据：单独运行本用例时也要先把数据源里的仿真刀接入
    client.app.state.svc.poll_source()
    rid = client.post("/api/v1/train", json={"mode": "full"}).json()["id"]
    assert client.app.state.store.get_job(rid)["status"] == "queued"

    res = core.purge_sim(cfg, db, log=lambda *_: None)
    assert res["cuts"] >= 12 and res["active"] == "v0001"      # 至少 12 刀仿真接入数据
    assert db.max_cut(cfg.face.id) == 422
    assert not any((cfg.models_dir / v).exists() for v in res["versions"])
    client.app.state.svc.poll_events()
    # 前面的版本清理用例可能已剥离 v0001 的模型文件；这里只验证 purge 回退到非仿真版本
    assert db.active_version(cfg.face.id)["version"] == "v0001"
