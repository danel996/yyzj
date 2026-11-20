import numpy as np

from yyzj.core import data
from yyzj.core.quality import check_cut
from algorithms.rf_lstm import features as fe


def _toy(T=60, S=12, seed=0):
    rng = np.random.default_rng(seed)
    V = 30 + rng.normal(0, 3, (T, S))
    V[rng.random((T, S)) < 0.05] = np.nan
    return V, np.full(T, 1.25)


def test_features_do_not_use_future_cuts():
    """改动 t 之后的数据不能影响第 t 刀的特征（无未来信息泄漏）。"""
    V, dt = _toy()
    means = fe.support_means(V[:40])
    t = np.array([30, 35])
    P1 = fe.prepare(V, dt, means)
    V2 = V.copy()
    V2[36:] += 50
    P2 = fe.prepare(V2, dt, means)
    np.testing.assert_array_equal(fe.tabular(P1, t, 5), fe.tabular(P2, t, 5))
    np.testing.assert_array_equal(fe.sequences(P1, t, 5, 30, 3), fe.sequences(P2, t, 5, 30, 3))


def test_inference_window_matches_full_history():
    """推理只取最近 INFER_WINDOW 刀，结果须与用全量历史计算一致。"""
    V, dt = _toy(T=120)
    means = fe.support_means(V)
    full = fe.tabular(fe.prepare(V, dt, means), np.array([len(V) - 1]), 5)
    w = fe.INFER_WINDOW
    win = fe.tabular(fe.prepare(V[-w:], dt[-w:], means), np.array([w - 1]), 5)
    np.testing.assert_allclose(full, win)


def test_feature_count():
    V, dt = _toy()
    X = fe.tabular(fe.prepare(V, dt, fe.support_means(V)), np.array([10]), 5)
    assert X.shape == (V.shape[1], fe.n_tabular(5))


def test_clean_masks_invalid(cfg):
    v = data.clean(np.array([-1, 0.3, 4.9, 5.0, 30, 61, np.nan]), cfg)
    assert np.isnan(v[[0, 1, 2, 5, 6]]).all()
    assert v[3] == 5.0 and v[4] == 30


def test_matrix_from_cuts_review_rules(cfg):
    n = cfg.face.n_supports
    row = [30.0] * n
    cuts = [
        {"values": row, "cut_time": "2025-01-01 00:00:00", "status": "auto_approved", "excluded": []},
        {"values": row, "cut_time": "2025-01-01 01:00:00", "status": "approved", "excluded": [3]},
        {"values": row, "cut_time": "2025-01-01 02:00:00", "status": "pending", "excluded": []},
        {"values": row, "cut_time": "2025-01-01 03:00:00", "status": "rejected", "excluded": []},
    ]
    Vt, _, _ = data.matrix_from_cuts(cuts, cfg, training=True)
    Vi, _, _ = data.matrix_from_cuts(cuts, cfg, training=False)
    assert np.isnan(Vt[1, 2]) and not np.isnan(Vt[1, 3])        # 剔除支架
    assert np.isnan(Vt[2]).all() and np.isnan(Vt[3]).all()       # 训练不用待审/驳回
    assert not np.isnan(Vi[2]).any() and np.isnan(Vi[3]).all()   # 推理用待审、不用驳回


def test_invalid_reading_fill_and_target(cfg):
    """-1 不作训练目标；作为输入时先用同一刀有效均值，整刀无效时用支架均值。其他无效值仍沿用前值。"""
    n = cfg.face.n_supports
    rows = [[30.0] * n, [30.0 + (i % 2) * 2 for i in range(n)], [-1.0] * n]
    rows[1][0] = -1.0
    rows[1][1] = 2.0                                              # 移架低压，非 -1
    cuts = [{"values": r, "cut_time": f"2025-01-01 0{i}:00:00", "status": "approved", "excluded": []}
            for i, r in enumerate(rows)]
    V, dt, inv = data.matrix_from_cuts(cuts, cfg, training=True)
    assert inv[1, 0] and not inv[1, 1] and inv[2].all()
    assert np.isnan(V[1, 0]) and np.isnan(V[2]).all()              # 不作目标
    means = np.full(n, 25.0)
    P = fe.prepare(V, dt, means, inv)
    assert np.isclose(P.F[1, 0], np.nanmean(V[1]))                # 同一推进位置的有效均值
    assert P.F[1, 1] == 30.0                                      # 非 -1：沿用上一刀
    np.testing.assert_array_equal(P.F[2], means)                  # 整刀无效：同一长度位置均值
    assert not P.M[1, 0]


def test_quality_rules(cfg):
    n = cfg.face.n_supports
    good = [30.0 + (i % 5) for i in range(n)]
    prev = [{"values": good, "distance_m": 1.0, "cut_time": "2025-01-01 00:00:00", "cut_no": 1}]
    cut = {"distance_m": 1.865, "cut_time": "2025-01-01 01:00:00", "cut_no": 2}
    r = check_cut([v + 0.5 for v in good], prev, cut, cfg)
    assert r["ok"] and r["excluded"] == []

    # invalid：无效读数占比超过 max_invalid_ratio → 拦截
    bad = list(good)
    for i in range(30):
        bad[i] = -1
    r = check_cut(bad, prev, cut, cfg)
    assert not r["ok"] and r["issues"][0]["rule"] == "invalid" and 1 in r["bad_supports"]

    # over_range：超量程数量超过 max_over_range → 拦截（少量超量程不算）
    over = list(good)
    over[: cfg.review.max_over_range + 1] = [99.0] * (cfg.review.max_over_range + 1)
    assert not check_cut(over, prev, cut, cfg)["ok"]
    few = list(good)
    few[0] = 99.0
    assert check_cut(few, prev, cut, cfg)["ok"]

    # shape：支架数不符 → 拦截
    assert check_cut(good[:-1], prev, cut, cfg)["issues"][0]["rule"] == "shape"

    # order：刀号不递增、推进距离/时间倒退 → 拦截
    back = {"distance_m": 0.5, "cut_time": "2025-01-01 01:00:00", "cut_no": 2}
    assert "order" in [i["rule"] for i in check_cut(good, prev, back, cfg)["issues"]]
    dup = {"distance_m": 1.865, "cut_time": "2025-01-01 01:00:00", "cut_no": 1}
    assert "order" in [i["rule"] for i in check_cut(good, prev, dup, cfg)["issues"]]


def test_quality_auto_exclude(cfg):
    """stuck / jump 只剔除命中的支架，不拦截整刀；剔除比例超限才升级为拦截。"""
    n = cfg.face.n_supports
    good = [30.0 + (i % 5) for i in range(n)]
    prev = [{"values": good, "distance_m": 1.0, "cut_time": "2025-01-01 00:00:00", "cut_no": 1}]
    cut = {"distance_m": 1.865, "cut_time": "2025-01-01 01:00:00", "cut_no": 2}

    jumpy = [v + (20 if i < 3 else 0) for i, v in enumerate(good)]
    r = check_cut(jumpy, prev, cut, cfg)
    assert r["ok"] and r["excluded"] == [1, 2, 3]
    assert "jump" in [i["rule"] for i in r["issues"]]

    # 少量支架连续 stuck_cuts 刀读数不变 → 只剔除这几个支架，整刀照常通过
    # （前 k 个支架固定为 30.0，其余随刀号变化，避免“全工作面卡死”被升级为拦截）
    k = 5

    def stuck_cut(j: int) -> list[float]:
        return [30.0] * k + [30.0 + ((i + j) % 4) for i in range(k, n)]

    stuck_prev = [{"values": stuck_cut(j), "distance_m": float(j), "cut_time": f"2025-01-01 0{j}:00:00",
                   "cut_no": j} for j in range(1, cfg.review.stuck_cuts + 1)]
    assert check_cut(good, prev, cut, cfg)["excluded"] == []          # 只重复一刀不算卡死
    last = stuck_prev[-1]
    r = check_cut(stuck_cut(cfg.review.stuck_cuts), stuck_prev,
                  {"distance_m": last["distance_m"] + 0.865, "cut_time": "2025-01-01 04:00:00",
                   "cut_no": cfg.review.stuck_cuts + 1}, cfg)
    assert r["ok"] and r["excluded"] == list(range(1, k + 1))
    assert "stuck" in [i["rule"] for i in r["issues"]]

    # 卡死支架占比超过 max_excluded_ratio（默认 15%）→ 升级为拦截
    flat = [30.0] * n
    flat_prev = [{"values": flat, "distance_m": float(j), "cut_time": f"2025-01-01 0{j}:00:00", "cut_no": j}
                 for j in range(1, cfg.review.stuck_cuts + 1)]
    whole = check_cut(flat, flat_prev,
                      {"distance_m": flat_prev[-1]["distance_m"] + 0.865, "cut_time": "2025-01-01 04:00:00",
                       "cut_no": cfg.review.stuck_cuts + 1}, cfg)
    assert not whole["ok"] and "excluded" in [i["rule"] for i in whole["issues"]]

    # 突跳支架同样按比例升级
    many = list(good)
    k = int(n * cfg.review.max_excluded_ratio) + 2
    many[:k] = [v + 20 for v in many[:k]]
    r = check_cut(many, prev, cut, cfg)
    assert "excluded" in [i["rule"] for i in r["issues"]] and not r["ok"]


def test_auto_review_mode_is_not_a_runtime_mode(cfg):
    """auto 不再是运行模式：默认 hybrid，旧库里的 auto 读出来按 hybrid 处理。"""
    from yyzj.storage.db import Db
    from yyzj.trainer.core import load_settings

    assert cfg.review.default_mode == "hybrid"
    db = Db(cfg.db_path.parent / "settings_test.db")
    db.put_settings({"review_mode": "auto"})
    assert load_settings(cfg, db)["review_mode"] == "hybrid"
    db.path.unlink(missing_ok=True)
