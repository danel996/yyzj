"""物理基线（EWMA）+ HGB 残差修正模型，训练与推理共用。

预测任务：已知第 t 刀及之前的清洗后压力 V[:t+1]，预测第 t+1 刀每个支架的压力。
HGB 学习的是「实测压力 − EWMA 物理基线」的残差；另用 0.1/0.9 分位回归给出
80% 区间，并在验证段做共形校准。
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field

import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor

from yyzj.config import Config
from yyzj.core.cancel import Cancelled
from algorithms.pb_hgb import features as fe

VAL_RATIO = 0.15
MIN_SAMPLES = 50
MIN_CUTS = 20


@dataclass
class HgbBundle:
    """一个 PB_HGB 版本推理所需的全部内容。"""

    reg: object                      # 点回归：拟合「实测 − 物理基线」
    low: object                      # 0.1 分位回归
    high: object                     # 0.9 分位回归
    q: float                         # 共形区间校准量（MPa）
    lags: int
    means: np.ndarray                # 支架均值，用于填充无效值
    half_life: float = fe.HALF_LIFE
    low_q: float = 0.1
    high_q: float = 0.9
    n_features: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ---------- 推理 ----------
    def _predict(self, P: fe.Prepared, t_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        X = fe.tabular(P, t_idx, self.lags)
        if self.n_features and X.shape[1] != self.n_features:
            raise ValueError(f"特征列数 {X.shape[1]} 与模型记录的 {self.n_features} 不一致，请重训")
        with self._lock:
            r = self.reg.predict(X)
            a = self.low.predict(X)
            b = self.high.predict(X)
        base = fe.baseline_next(P, t_idx).reshape(-1)
        values = np.clip(base + r, 0.0, None)
        lo = np.clip(base + np.minimum(a, b) - self.q, 0.0, None)
        hi = np.clip(base + np.maximum(a, b) + self.q, lo, None)
        return values, lo, hi

    def predict_prepared(self, P: fe.Prepared, t_idx: np.ndarray) -> np.ndarray:
        return self._predict(P, t_idx)[0]

    def predict_at(self, V: np.ndarray, dt: np.ndarray, t_idx: np.ndarray, inv=None,
                   return_parts: bool = False):
        """对每个 t 预测 t+1，返回 (len(t_idx)*S,)。inv 为 -1 无效值标记。"""
        P = fe.prepare(V, dt, self.means, inv, self.half_life)
        values, lo, hi = self._predict(P, t_idx)
        return (values, lo, hi) if return_parts else values

    def predict_next(self, V: np.ndarray, dt: np.ndarray, horizon: int = 1, inv=None
                     ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """用截至最后一刀的数据预测之后 horizon 刀，返回 (values, lo, hi)，形状 (horizon, S)。

        多刀时把上一步预测值当作实测值追加，再重新计算物理基线与修正特征。
        """
        V = np.asarray(V, dtype=float)
        dt = np.asarray(dt, dtype=float)
        inv = np.zeros(V.shape, bool) if inv is None else np.asarray(inv, dtype=bool)
        if len(V) < self.lags:
            raise ValueError(f"至少需要 {self.lags} 刀历史数据")
        step = float(np.median(dt)) if len(dt) else 1.25
        values, los, his = [], [], []
        for _ in range(int(horizon)):
            y, lo, hi = self.predict_at(V, dt, np.array([len(V) - 1]), inv=inv, return_parts=True)
            values.append(y)
            los.append(lo)
            his.append(hi)
            V = np.vstack([V, y[None, :]])
            inv = np.vstack([inv, np.zeros((1, V.shape[1]), bool)])
            dt = np.append(dt, step)
        return np.vstack(values), np.vstack(los), np.vstack(his)


# ---------- 训练 ----------
def _fit(X: np.ndarray, y: np.ndarray, cfg: Config, quantile: float | None = None, seed: int = 42):
    """HGB 原生支持 NaN 特征；这里仍按有效目标筛选，避免把缺测当监督信号。"""
    h = cfg.pb_hgb
    ok = np.isfinite(y)
    if int(ok.sum()) < MIN_SAMPLES:
        raise ValueError(f"有效训练样本太少（{int(ok.sum())}），至少需要 {MIN_SAMPLES}")
    kw = dict(
        learning_rate=float(h.hgb_learning_rate),
        max_iter=int(h.hgb_max_iter),
        max_leaf_nodes=int(h.hgb_max_leaf_nodes),
        min_samples_leaf=int(h.hgb_min_samples_leaf),
        l2_regularization=float(h.hgb_l2),
        random_state=seed,
    )
    model = (HistGradientBoostingRegressor(loss="quantile", quantile=float(quantile), **kw)
             if quantile is not None else
             HistGradientBoostingRegressor(loss="absolute_error", **kw))
    model.fit(X[ok], y[ok])
    return model


def _xy(V: np.ndarray, P: fe.Prepared, t_idx: np.ndarray, lags: int):
    """返回 (特征, 残差目标, 物理基线, 实测)；只保留目标与基线都有效的样本。"""
    X = fe.tabular(P, t_idx, lags)
    y = fe.targets(V, t_idx)
    b = fe.baseline_next(P, t_idx).reshape(-1)
    ok = np.isfinite(y) & np.isfinite(b)
    return X[ok], (y - b)[ok], b[ok], y[ok]


def _conformal_q(bundle: HgbBundle, X: np.ndarray, base: np.ndarray, y: np.ndarray) -> float:
    """区间覆盖率目标 80%：取 max(下限−实测, 实测−上限, 0) 的 0.8 分位。"""
    if not len(y):
        return 0.0
    a = np.asarray(bundle.low.predict(X), dtype=float)
    b = np.asarray(bundle.high.predict(X), dtype=float)
    lo = base + np.minimum(a, b)
    hi = base + np.maximum(a, b)
    ok = np.isfinite(y) & np.isfinite(lo) & np.isfinite(hi)
    if not ok.any():
        return 0.0
    excess = np.maximum(np.maximum(lo[ok] - y[ok], y[ok] - hi[ok]), 0.0)
    return float(np.quantile(excess, 0.8))


def train_bundle(V: np.ndarray, dt: np.ndarray, cfg: Config, base: HgbBundle | None = None,
                 seed: int = 42, log=print, inv=None, cancel=None) -> HgbBundle:
    """训练 PB_HGB。

    训练段前 85% 拟合 HGB，后 15% 校准 80% 区间；HGB 不支持增量学习，
    因此 finetune 与 full 都从头训练（base 只用于延续物理基线参数，不继承权重）。
    """
    if cancel is not None and cancel():
        raise Cancelled("PB_HGB 训练已取消")
    V = np.asarray(V, dtype=float)
    dt = np.asarray(dt, dtype=float)
    T, S = V.shape
    L = int(cfg.train.lags)
    t_all = fe.valid_inputs(T, L)[:-1]
    if len(t_all) < MIN_CUTS:
        raise ValueError(f"训练数据过少：{T} 刀（至少需要 {MIN_CUTS + L} 刀）")
    means = fe.support_means(V)
    half_life = float(base.half_life) if base is not None else float(cfg.pb_hgb.half_life)
    P = fe.prepare(V, dt, means, inv, half_life)

    n_val = max(5, int(len(t_all) * VAL_RATIO))
    t_tr, t_val = t_all[:-n_val], t_all[-n_val:]
    Xtr, rtr, _, _ = _xy(V, P, t_tr, L)
    Xva, _, bva, yva = _xy(V, P, t_val, L)
    log(f"PB_HGB 训练样本 {len(rtr)}，校准样本 {len(yva)}，物理基线半衰期 {half_life:g} 刀")

    reg = _fit(Xtr, rtr, cfg, seed=seed)
    if cancel is not None and cancel():
        raise Cancelled("PB_HGB 训练已取消")
    low = _fit(Xtr, rtr, cfg, quantile=float(cfg.pb_hgb.low_quantile), seed=seed)
    if cancel is not None and cancel():
        raise Cancelled("PB_HGB 训练已取消")
    high = _fit(Xtr, rtr, cfg, quantile=float(cfg.pb_hgb.high_quantile), seed=seed)
    bundle = HgbBundle(reg=reg, low=low, high=high, q=0.0, lags=L, means=means,
                       half_life=half_life, low_q=float(cfg.pb_hgb.low_quantile),
                       high_q=float(cfg.pb_hgb.high_quantile), n_features=fe.n_tabular(L))
    if cfg.pb_hgb.conformal_q is not None:
        bundle.q = float(cfg.pb_hgb.conformal_q)
        log(f"PB_HGB 共形常数 Q={bundle.q:.3f} MPa（来自 [pb_hgb].conformal_q）")
    else:
        bundle.q = _conformal_q(bundle, Xva, bva, yva)
        log(f"PB_HGB 共形常数 Q={bundle.q:.3f} MPa（校准段 {len(yva)} 个样本）")
    return bundle


def refit(bundle: HgbBundle, V: np.ndarray, dt: np.ndarray, cfg: Config, seed: int = 42,
          inv=None, log=print, cancel=None) -> HgbBundle:
    """在全部数据上重训 HGB；共形常数沿用训练阶段的校准结果。"""
    if cancel is not None and cancel():
        raise Cancelled("PB_HGB 训练已取消")
    V = np.asarray(V, dtype=float)
    dt = np.asarray(dt, dtype=float)
    T, S = V.shape
    L = bundle.lags
    t_all = fe.valid_inputs(T, L)[:-1]
    means = fe.support_means(V)
    P = fe.prepare(V, dt, means, inv, bundle.half_life)
    X, r, _, _ = _xy(V, P, t_all, L)
    log(f"PB_HGB 用全部 {len(r)} 个样本补训")
    return HgbBundle(
        reg=_fit(X, r, cfg, seed=seed),
        low=_fit(X, r, cfg, quantile=bundle.low_q, seed=seed),
        high=_fit(X, r, cfg, quantile=bundle.high_q, seed=seed),
        q=bundle.q, lags=L, means=means, half_life=bundle.half_life,
        low_q=bundle.low_q, high_q=bundle.high_q, n_features=bundle.n_features,
    )


def evaluate_on(bundle: HgbBundle, V: np.ndarray, dt: np.ndarray, first_target: int, inv=None):
    """在 [first_target, T) 刀上做逐刀一步预测（输入只用之前的真实数据）。

    返回 (y_true, y_pred, y_persistence)。
    """
    V = np.asarray(V, dtype=float)
    P = fe.prepare(V, dt, bundle.means, inv, bundle.half_life)
    t_idx = np.arange(max(first_target, bundle.lags) - 1, len(V) - 1)
    y_pred = bundle.predict_prepared(P, t_idx)
    return fe.targets(V, t_idx), y_pred, fe.persistence(P, t_idx)
