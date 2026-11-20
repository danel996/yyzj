"""RF + LSTM + 线性融合模型，训练与推理共用。

预测任务：已知第 t 刀及之前的清洗后压力 V[:t+1]，预测第 t+1 刀每个支架的压力。
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

import numpy as np
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import LinearRegression

from yyzj.config import TrainCfg
from yyzj.core.cancel import Cancelled
from algorithms.rf_lstm import features as fe

VAL_RATIO = 0.15


def _train_threads() -> int:
    """并行训练时由 runner 注入的计算线程数；独立脚本默认使用全部核。"""
    try:
        value = int(os.environ.get("YYZJ_TRAIN_THREADS", "0"))
    except ValueError:
        return -1
    return value if value > 0 else -1


def _keras():
    from tensorflow import keras  # 延迟导入，避免不需要模型的进程加载 TF
    return keras


def build_lstm(lags: int, units: int):
    keras = _keras()
    model = keras.Sequential([
        keras.layers.Input((lags, fe.LSTM_CHANNELS)),
        keras.layers.LSTM(units),
        keras.layers.Dropout(0.1),
        keras.layers.Dense(16, activation="relu"),
        keras.layers.Dense(1),
    ])
    model.compile(optimizer=keras.optimizers.Adam(1e-3), loss="huber")
    return model


@dataclass
class Ensemble:
    rf: RandomForestRegressor
    lstm: object
    lags: int
    means: np.ndarray            # 支架均值，用于填充无效值
    mu: float                    # LSTM 标准化参数
    sigma: float
    coef: np.ndarray             # 融合系数 [rf, lstm, persistence]
    intercept: float
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ---------- 推理 ----------
    def _parts(self, P: fe.Prepared, t_idx: np.ndarray):
        X = fe.tabular(P, t_idx, self.lags)
        Xs = fe.sequences(P, t_idx, self.lags, self.mu, self.sigma)
        with self._lock:
            rf = self.rf.predict(X)
            z = np.asarray(self.lstm(Xs, training=False)).reshape(-1) if len(Xs) <= 4096 \
                else self.lstm.predict(Xs, batch_size=4096, verbose=0).reshape(-1)
        return rf, z * self.sigma + self.mu, fe.persistence(P, t_idx)

    def _combine(self, rf, lstm, pers):
        return np.column_stack([rf, lstm, pers]) @ self.coef + self.intercept

    def predict_at(self, V: np.ndarray, dt: np.ndarray, t_idx: np.ndarray, return_parts=False, inv=None):
        """对每个 t 预测 t+1，返回 (len(t_idx)*S,)。inv 为 -1 无效值标记。"""
        P = fe.prepare(V, dt, self.means, inv)
        rf, lstm, pers = self._parts(P, t_idx)
        y = self._combine(rf, lstm, pers)
        return (y, rf, lstm, pers) if return_parts else y

    def predict_next(self, V: np.ndarray, dt: np.ndarray, horizon: int = 1, inv=None) -> np.ndarray:
        """用最近 INFER_WINDOW 刀预测之后 horizon 刀，返回 (horizon, S)；多刀时递推。"""
        V = np.asarray(V, dtype=float)[-fe.INFER_WINDOW:]
        dt = np.asarray(dt, dtype=float)[-fe.INFER_WINDOW:]
        inv = np.zeros(V.shape, bool) if inv is None else np.asarray(inv, dtype=bool)[-fe.INFER_WINDOW:]
        if len(V) < self.lags:
            raise ValueError(f"至少需要 {self.lags} 刀历史数据")
        step = float(np.median(dt))
        out = []
        for _ in range(horizon):
            y = self.predict_at(V, dt, np.array([len(V) - 1]), inv=inv)
            out.append(y)
            V = np.vstack([V, y[None, :]])[-fe.INFER_WINDOW:]
            inv = np.vstack([inv, np.zeros((1, V.shape[1]), bool)])[-fe.INFER_WINDOW:]
            dt = np.append(dt, step)[-fe.INFER_WINDOW:]
        return np.vstack(out)


# ---------- 训练 ----------
def _samples(V: np.ndarray, t_idx: np.ndarray, S: int):
    y = fe.targets(V, t_idx)
    return y, np.isfinite(y)


def _fit_rf(cfg: TrainCfg, X, y, seed: int):
    rf = RandomForestRegressor(
        n_estimators=cfg.rf_trees, max_depth=cfg.rf_max_depth, min_samples_leaf=3,
        max_features=0.5, n_jobs=_train_threads(), random_state=seed,
    )
    rf.fit(X, y)
    return rf


def _fit_lstm(model, Xs, yz, epochs, batch, Xv=None, yv=None, verbose=0, cancel=None):
    keras = _keras()
    cb = []
    val = None
    if Xv is not None and len(Xv):
        val = (Xv, yv)
        cb = [keras.callbacks.EarlyStopping(patience=4, restore_best_weights=True)]
    if cancel is not None:
        class _Cancel(keras.callbacks.Callback):
            def on_epoch_end(self, epoch, logs=None):
                if cancel():
                    raise Cancelled("RF_LSTM 训练已取消")
        cb.append(_Cancel())
    if epochs > 0 and len(Xs):
        model.fit(Xs, yz, validation_data=val, epochs=epochs, batch_size=batch,
                  shuffle=True, verbose=verbose, callbacks=cb)
    return model


def _check_cancel(cancel):
    if cancel is not None and cancel():
        raise Cancelled("RF_LSTM 训练已取消")


def train_ensemble(V: np.ndarray, dt: np.ndarray, cfg: TrainCfg, base: Ensemble | None = None,
                   seed: int = 42, log=print, inv=None, cancel=None) -> Ensemble:
    """训练融合模型。base 不为空时 LSTM 在其权重上微调（增量），否则从头训练（全量）。

    训练段前 85% 拟合 RF/LSTM，后 15% 拟合融合系数；随后 RF 在全部数据上重训，LSTM 再微调。
    inv 为 -1 无效值标记：这些点不作训练目标（V 中已为 NaN），作为输入时按邻域均值填充。
    """
    keras = _keras()
    keras.utils.set_random_seed(seed)
    _check_cancel(cancel)
    V = np.asarray(V, dtype=float)
    T, S = V.shape
    L = cfg.lags
    t_all = fe.valid_inputs(T, L)[:-1]
    if len(t_all) < 20:
        raise ValueError(f"训练数据过少：{T} 刀")
    means = fe.support_means(V)
    P = fe.prepare(V, dt, means, inv)
    finite = V[np.isfinite(V)]
    mu, sigma = (base.mu, base.sigma) if base else (float(finite.mean()), float(finite.std() or 1.0))

    n_val = max(5, int(len(t_all) * VAL_RATIO))
    t_tr, t_val = t_all[:-n_val], t_all[-n_val:]

    def data(t_idx):
        y, ok = _samples(V, t_idx, S)
        return (fe.tabular(P, t_idx, L)[ok], fe.sequences(P, t_idx, L, mu, sigma)[ok],
                fe.persistence(P, t_idx)[ok], y[ok])

    Xtr, Str, _, ytr = data(t_tr)
    Xva, Sva, pva, yva = data(t_val)
    log(f"训练样本 {len(ytr)}，验证样本 {len(yva)}，{'增量' if base else '全量'}训练")

    rf = _fit_rf(cfg, Xtr, ytr, seed)
    _check_cancel(cancel)
    if base is not None:
        lstm = keras.models.clone_model(base.lstm)
        lstm.set_weights(base.lstm.get_weights())
        lstm.compile(optimizer=keras.optimizers.Adam(5e-4), loss="huber")
        epochs = cfg.finetune_epochs
    else:
        lstm = build_lstm(L, cfg.lstm_units)
        epochs = cfg.lstm_epochs
    _fit_lstm(lstm, Str, (ytr - mu) / sigma, epochs, cfg.batch_size, Sva, (yva - mu) / sigma,
              cancel=cancel)
    _check_cancel(cancel)

    rf_va = rf.predict(Xva)
    lstm_va = np.asarray(lstm.predict(Sva, batch_size=4096, verbose=0)).reshape(-1) * sigma + mu
    meta = LinearRegression().fit(np.column_stack([rf_va, lstm_va, pva]), yva)
    log(f"融合系数 RF={meta.coef_[0]:.3f} LSTM={meta.coef_[1]:.3f} 上一刀={meta.coef_[2]:.3f} "
        f"截距={meta.intercept_:.3f}")

    ens = Ensemble(rf=rf, lstm=lstm, lags=L, means=means, mu=mu, sigma=sigma,
                   coef=meta.coef_.astype(float), intercept=float(meta.intercept_))
    return refit(ens, V, dt, cfg, seed=seed, inv=inv, cancel=cancel)


def refit(ens: Ensemble, V: np.ndarray, dt: np.ndarray, cfg: TrainCfg, seed: int = 42,
          inv=None, cancel=None) -> Ensemble:
    """在全部数据上补训：RF 重训，LSTM 微调 refit_epochs 轮，融合系数不变。"""
    _check_cancel(cancel)
    V = np.asarray(V, dtype=float)
    T, S = V.shape
    t_all = fe.valid_inputs(T, ens.lags)[:-1]
    means = fe.support_means(V)
    P = fe.prepare(V, dt, means, inv)
    y, ok = _samples(V, t_all, S)
    rf = _fit_rf(cfg, fe.tabular(P, t_all, ens.lags)[ok], y[ok], seed)
    _check_cancel(cancel)
    Xs = fe.sequences(P, t_all, ens.lags, ens.mu, ens.sigma)[ok]
    _fit_lstm(ens.lstm, Xs, (y[ok] - ens.mu) / ens.sigma, cfg.refit_epochs, cfg.batch_size,
              cancel=cancel)
    return Ensemble(rf=rf, lstm=ens.lstm, lags=ens.lags, means=means, mu=ens.mu, sigma=ens.sigma,
                    coef=ens.coef, intercept=ens.intercept)


def evaluate_on(ens: Ensemble, V: np.ndarray, dt: np.ndarray, first_target: int, inv=None):
    """在 [first_target, T) 刀上做逐刀一步预测（输入只用之前的真实数据）。

    返回 (y_true, y_pred, y_persistence)。
    """
    V = np.asarray(V, dtype=float)
    t_idx = np.arange(max(first_target, ens.lags) - 1, len(V) - 1)
    y_pred, _, _, pers = ens.predict_at(V, dt, t_idx, return_parts=True, inv=inv)
    return fe.targets(V, t_idx), y_pred, pers
