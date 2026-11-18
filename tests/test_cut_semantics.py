"""大屏刀号口径整改（T20）：标定后立即推送、预测目标/gap、3D 第 1 刀一致、/surface 过滤。

不训练真实模型：向 rt.svc.models 注入假 predictor，只验证刀号口径与推送内容。
"""
from fastapi.testclient import TestClient

from tests._util import load_test_config
from yyzj.server.app import create_app


class _FakePredictor:
    """可预测的假模型：predict_for_cut / predict_horizons 都按基准刀号生成稳定数值。"""

    def predict_for_cut(self, base_cut):
        return [30.0 + base_cut, 40.0 + base_cut], None, None

    def predict_horizons(self, base_cut, n):
        return [[30.0 + base_cut + h, 40.0 + base_cut + h] for h in range(1, n + 1)]


def _client(tmp_path):
    cfg = load_test_config(tmp_path, fid="40109", n_supports=2)
    return TestClient(create_app(cfg, background=False, store=cfg.store))


def _seed(rt, n=5, *, until=5, confirmed=1, predictions=False):
    for i in range(1, n + 1):
        rt.db.insert_cut("40109", i, round(i * 0.865, 3), f"2026-11-18 10:{i:02d}:00",
                         [30.0 + i, 40.0 + i], "real", "approved", {})
    rt.db.set_numbering("40109", confirmed_until_cut=until, numbering_confirmed=confirmed,
                        next_cut_no=n + 1, next_distance_m=round((n + 1) * 0.865, 4))
    if predictions:
        rt.db.save_prediction("40109", 6, 5, "v0001", [31.0, 41.0], algorithm="RF_LSTM")


def _inject_model(rt):
    """注入假 RF_LSTM 模型，让 refresh_prediction / surface_forecast 产出稳定数值。"""
    rt.svc.models["RF_LSTM"] = {"predictor": _FakePredictor(),
                               "meta": {"status": "active"}, "version": "v0001",
                               "title": "RF_LSTM"}


def _capture_publish(app):
    """捕获推送给 WS 的消息：直接拦截 hub.publish（create_app 的 publish 闭包运行期查找）。"""
    hub = app.state.hub
    captured: list = []
    original = hub.publish

    def spy(face_id, msg_type, data):
        captured.append((face_id, msg_type, data))
        original(face_id, msg_type, data)

    hub.publish = spy
    return captured


def test_anchor_repushes_live_and_prediction(tmp_path):
    """保存标定后：预测 target/base/gap 正确，live 立即换成新刀号，均不等 OPC 周期。"""
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt, confirmed=0)          # 未确认编号：标定跳号后当前刀应带“推断”角标
        _inject_model(rt)
        # 模拟此前一次 live 推送（OPC 在线时的最近一次采集）
        rt.opc_update(live={"values": [30.5, 40.5], "at": "2026-11-18 11:00:00",
                            "cut_no": 5, "distance_m": 4.325, "numbering": "confirmed"})
        captured = _capture_publish(client.app)

        res = client.post("/api/v1/faces/40109/anchor",
                          json={"anchor_cut": 420, "mode": "forward", "operator": "张三"})
        assert res.status_code == 200, res.text
        assert res.json()["next_cut_no"] == 421

        # 预测：目标刀 421、基准库内末刀 405...（此处库内末刀 5）→ gap = 421-5-1
        pred = rt.svc.latest_prediction
        assert pred["target_cut"] == 421
        assert pred["base_cut"] == 5
        assert pred["gap_cuts"] == 415
        assert pred["target_distance_m"] == round(5 * 0.865 + 416 * 0.865, 4)
        pred_msgs = [(t, d) for _, t, d in captured if t == "prediction"]
        assert pred_msgs and pred_msgs[-1][1] is pred

        # live 立即改刀号：当前刀 K=420，距离 = 下一刀距离 − 一步；推断角标如实
        live_msgs = [d for _, t, d in captured if t == "live"]
        assert live_msgs, "标定后应立即推送一次 live"
        live = live_msgs[-1]
        assert live["cut_no"] == 420
        assert live["distance_m"] == round(res.json()["next_distance_m"] - 0.865, 4)
        assert live["values"] == [30.5, 40.5]
        assert live["numbering"] == "inferred"    # 420 > 已确认水位 5 且未整体确认
        assert rt.opc_snapshot()["live"]["cut_no"] == 420

        # 接口：当初对第 K 刀做的预测可按刀号取（输出面板同一刀对比）
        r = client.get("/api/v1/predictions/421")
        assert r.status_code == 200
        assert r.json()["algorithms"]["RF_LSTM"]["values"] == pred["series"][0]["values"]
        assert client.get("/api/v1/predictions/5").json()["algorithms"] == {}  # 该刀无预测


def test_confirm_numbering_republishes_prediction(tmp_path):
    """确认编号后立即重推预测：numbering 角标随之变成 confirmed。"""
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt, confirmed=0)
        _inject_model(rt)
        captured = _capture_publish(client.app)

        res = client.post("/api/v1/faces/40109/numbering/confirm", json={"note": "核对无误"})
        assert res.status_code == 200, res.text
        assert res.json()["confirmed_until_cut"] == 5
        pred = rt.svc.latest_prediction
        assert pred["target_cut"] == 6 and pred["numbering"] == "confirmed"
        pred_msgs = [(t, d) for _, t, d in captured if t == "prediction"]
        assert pred_msgs and pred_msgs[-1][1]["numbering"] == "confirmed"


def test_surface_forecast_follows_numbering_and_matches_latest_prediction(tmp_path):
    """3D 预测曲面：第 1 刀与预测面板同一份数值；跳号后从标定的下一刀开始编号。"""
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        _seed(rt)
        _inject_model(rt)
        msgs = rt.svc.refresh_prediction()
        latest = rt.svc.latest_prediction
        assert latest["target_cut"] == 6

        out = rt.svc.surface_forecast(algorithm="RF_LSTM")
        assert [i["cut_no"] for i in out["items"][:3]] == [6, 7, 8]
        # 第 1 刀与预测面板完全一致（同一份 latest_prediction 数值）
        assert out["items"][0]["values"] == latest["series"][0]["values"]
        assert out["items"][0]["distance_m"] == round(5 * 0.865 + 0.865, 3)
        # 第 2 刀起为递推结果
        assert out["items"][1]["values"] == [30.0 + 5 + 2, 40.0 + 5 + 2]

        # 标定跳号（当前刀 420）后：曲面从 421 开始编号，第 1 刀仍与预测面板一致
        rt.db.set_numbering("40109", next_cut_no=421, next_distance_m=364.6)
        rt.svc.latest_prediction = None
        rt.svc.refresh_prediction()
        latest = rt.svc.latest_prediction
        assert latest["target_cut"] == 421 and latest["gap_cuts"] == 415
        out = rt.svc.surface_forecast(algorithm="RF_LSTM")
        assert [i["cut_no"] for i in out["items"][:3]] == [421, 422, 423]
        assert out["items"][0]["values"] == latest["series"][0]["values"]
        assert out["items"][0]["distance_m"] == 364.6
        assert out["items"][1]["distance_m"] == round(364.6 + 0.865, 3)


def test_surface_filters_rejected_cuts(tmp_path):
    """/surface 实测不画被驳回的刀；待处理的刀照常画并带状态标记。"""
    with _client(tmp_path) as client:
        rt = client.app.state.registry.get("40109")
        rt.db.insert_cut("40109", 1, 0.865, "2026-11-18 10:01:00", [30.0, 40.0],
                         "real", "approved", {})
        rt.db.insert_cut("40109", 2, 1.730, "2026-11-18 10:02:00", [31.0, 41.0],
                         "real", "pending", {})
        rt.db.insert_cut("40109", 3, 2.595, "2026-11-18 10:03:00", [32.0, 42.0],
                         "real", "rejected", {})
        res = client.get("/api/v1/surface")
        assert res.status_code == 200, res.text
        items = res.json()["items"]
        assert [i["cut_no"] for i in items] == [1, 2]
        assert items[1]["status"] == "pending"
