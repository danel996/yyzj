"""pb_hgb 训练与推理：物理基线（Burgers 外推到「下一刀」）+ HGB 残差修正。

与 pb_hgb/zhijia_5min.py 的关系：
    - 35 个特征名与顺序完全复用 `_features`（从 params_5min.json 读，保证与预训练权重同构）；
    - 目标从「5 分钟后」换成「下一刀刀内最大压力 − 物理基线」；
    - 物理基线把 Burgers 时效曲线由 tt 外推到 tt + dwell_min。
这样既保住「物理基线+HGB修正」的算法定义，又与 rf_lstm 的「下一刀 172 架压力」直接可比 MAE。
"""
from __future__ import annotations

import json
import hashlib
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from yyzj.config import Config
from yyzj.storage.db import Db
from pb_hgb import zhijia_5min as z5

STATE_MIN_ROWS = 30          # 少于该行数（2.5 小时）无法构造特征
MIN_TRAIN_CUTS = 50          # 与 rf_lstm 一致：训练段至少 50 刀
ALIGN_TOLERANCE = 0.25       # 5 分钟数据自动识别的刀数与 cuts 表相差超过该比例时告警


# ---------- 时间工具 ----------
def parse_time(value) -> pd.Timestamp:
    return pd.Timestamp(value)


def minutes(value: float) -> pd.Timedelta:
    return pd.Timedelta(minutes=float(value))


def format_time(value) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d %H:%M:%S")


# ---------- 模型包 ----------
def feature_hash(features) -> str:
    """特征列顺序的指纹：训练时写入 params_hgb.json，加载时校验。"""
    return hashlib.sha1("|".join(map(str, features)).encode("utf-8")).hexdigest()


@dataclass
class HgbBundle:
    """一个 pb_hgb 版本的推理所需全部内容（joblib 存 reg/q，json 存其余）。

    horizon_scale 标记模型训练时的目标尺度：
        "next_cut"  下一刀刀内最大压力（本系统使用）
        "5min"      5 分钟后压力（交付包预训练权重，不能用于下一刀面板）
    """

    reg: object
    q10: object
    q90: object
    Q: float
    burgers: dict
    features: list = field(default_factory=list)
    n_supports: int = 172
    dwell_min: float = 60.0
    warn: float = 0.5
    horizon_scale: str = "next_cut"

    def predict(self, X: np.ndarray, p2: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """X: (n, C, F)；p2: (n, C)；返回 (values, lo, hi)，均为 (n, C)。"""
        if self.horizon_scale != "next_cut":
            raise ValueError(f"pb_hgb 模型目标尺度为 {self.horizon_scale}，不能用于下一刀预测")
        if self.features and X.shape[-1] != len(self.features):
            raise ValueError(f"特征列数 {X.shape[-1]} 与模型记录的 {len(self.features)} 不一致，"
                             f"特征顺序可能已变动，请重训")
        sh = p2.shape
        Xf = X.reshape(-1, X.shape[-1])
        values = p2 + self.reg.predict(Xf).reshape(sh)
        a = p2 + self.q10.predict(Xf).reshape(sh)
        b = p2 + self.q90.predict(Xf).reshape(sh)
        lo = np.minimum(a, b) - self.Q
        hi = np.maximum(a, b) + self.Q
        return values, lo, hi


@dataclass
class Dataset:
    """5 分钟矩阵 + 按刀对齐后的训练样本（每刀一个起点，目标是下一刀刀内最大压力）。"""

    times: np.ndarray
    A: np.ndarray
    B: np.ndarray
    rows: np.ndarray            # (n,) 每刀的起止：该刀停留内最后一个有效行下标
    targets: np.ndarray         # (n, S) 下一刀刀内最大压力
    persist: np.ndarray         # (n, S) 本刀刀内最大压力（“沿用上一刀”基线）
    cut_nos: np.ndarray         # (n,) 目标刀号
    cut_from: int = 0
    cut_to: int = 0
    state: object | None = None      # 缓存的 zhijia_5min._state，训练/评估共用，避免重复递推

    def __len__(self) -> int:
        return int(len(self.rows))

    def subset(self, first: int) -> "Dataset":
        return Dataset(self.times, self.A, self.B, self.rows[first:], self.targets[first:],
                       self.persist[first:], self.cut_nos[first:], self.cut_from, self.cut_to,
                       state=self.state)


# ---------- 参数 ----------
def load_pretrained_params(cfg: Config) -> dict:
    """读预训练的参数文件（Burgers 系数、特征名、支架数、Q）。找不到时报错，不静默编造。"""
    path = cfg.path(cfg.hgb.pretrained_dir) / "params_5min.json"
    if not path.exists():
        raise FileNotFoundError(
            f"缺少 pb_hgb 参数文件 {path}；请把交付包的 models/params_5min.json 放回该目录，"
            f"或修改 [hgb].pretrained_dir")
    return json.loads(path.read_text(encoding="utf-8"))


# ---------- 数据集 ----------
def _windows(db: Db, cfg: Config, cuts: list[dict], times: np.ndarray) -> tuple[list[dict], list[int]]:
    """把 cuts 表按时间对齐到 5 分钟时间轴，返回 (可用刀记录, 每刀起始行下标)。"""
    rows: list[dict] = []
    starts: list[int] = []
    prev = -1
    for c in cuts:
        if not c.get("cut_time"):
            continue
        t = np.datetime64(pd.Timestamp(c["cut_time"]))
        if t < times[0] or t > times[-1]:
            continue
        s = int(np.searchsorted(times, t, side="left"))
        if s <= prev:          # 与上一刀落在同一 5 分钟行，无法切窗
            continue
        rows.append(c)
        starts.append(s)
        prev = s
    return rows, starts


def _detect_cut_count(A: np.ndarray, B: np.ndarray) -> int:
    """用 5 分钟数据自身识别移架，得到刀位窗口数（仅用于与 cuts 表对齐校验）。"""
    from pb_hgb import zhijia_forecast as zf

    adv = zf.detect_advances(z5._clean(A), z5._clean(B))
    _, _, M = zf.cut_table(z5._clean(A), adv, include_last=False)
    return int(len(M))


def _sample_windows(A: np.ndarray, cfg: Config, used: list[dict], starts: list[int]):
    """按刀窗口构造样本：返回 (rows, targets, persist, cut_nos)。

    rows 是「下一刀起点前的最后一行」，targets 是下一刀窗口内的逐支架最大值。
    `build_dataset` 与 `valid_target_cuts` 共用，保证训练与“是否有新数据”的判断口径一致。
    """
    rows, targets, persist, cut_nos = [], [], [], []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        for i in range(len(used) - 2):
            s0, s1, s2 = starts[i], starts[i + 1], starts[i + 2]
            if s1 <= s0 or s2 <= s1:
                continue
            if s1 - 1 < 3:          # 特征用到 t-3，负索引会取到未来数据
                continue
            # 开采初期前 start_m 米不参与统计（与 zhijia_forecast 的口径一致）
            target_cut = used[i + 1]
            distance = target_cut.get("distance_m")
            if distance is not None and float(distance) < float(cfg.hgb.start_m):
                continue
            rows.append(s1 - 1)
            targets.append(np.nanmax(A[s1:s2], axis=0))
            persist.append(np.nanmax(A[s0:s1], axis=0))
            cut_nos.append(int(target_cut["cut_no"]))
    return rows, targets, persist, cut_nos


def valid_target_cuts(db: Db, cfg: Config, cuts: list[dict] | None = None) -> np.ndarray:
    """5 分钟数据真正覆盖、可作训练目标的刀号（升序）。

    轻量版 `build_dataset`：只做时间对齐与窗口最大值，不跑移架检测/特征。
    供 `trainer.due_mode` 判断“验证窗口是否真的落在当前版本训练截止之后”——
    cuts 表里的新刀如果没有 p5 数据，不能算作可训练的新数据，否则会每 2 秒重试一次。
    """
    face, n = cfg.face.id, int(cfg.face.n_supports)
    times, A, B = db.p5_pair(face)
    if A is None or B is None or len(times) < STATE_MIN_ROWS or A.shape[1] < n:
        return np.array([], dtype=int)
    cuts = list(cuts if cuts is not None else db.all_cuts(face))
    used, starts = _windows(db, cfg, cuts, times)
    if len(used) < 3:
        return np.array([], dtype=int)
    rows, targets, _persist, cut_nos = _sample_windows(A[:, :n], cfg, used, starts)
    if not rows:
        return np.array([], dtype=int)
    valid = np.isfinite(np.asarray(targets, dtype=float)).any(axis=1)
    return np.asarray(cut_nos, dtype=int)[valid]


def build_dataset(db: Db, cfg: Config, cuts: list[dict] | None = None, log=print) -> Dataset:
    """从 p5 表与 cuts 表构造训练样本；对不上时告警，不静默。"""
    face, n = cfg.face.id, int(cfg.face.n_supports)
    times, A, B = db.p5_pair(face)
    if len(times) < STATE_MIN_ROWS:
        raise RuntimeError(f"5 分钟数据不足：只有 {len(times)} 行（至少 {STATE_MIN_ROWS} 行）")
    if A.shape[1] < n or B.shape[1] < n:
        raise RuntimeError(f"5 分钟数据的支架列数（{A.shape[1]}）少于 [face].n_supports={n}")
    A, B = A[:, :n], B[:, :n]
    if np.isfinite(A).mean() < 0.05:
        raise RuntimeError("5 分钟数据几乎全是缺测，无法训练")

    cuts = list(cuts if cuts is not None else db.all_cuts(face))
    used, starts = _windows(db, cfg, cuts, times)
    if len(used) < 3:
        raise RuntimeError("cuts 表与 5 分钟数据无法对齐（可用刀数不足 3）")
    missing = len(cuts) - len(used)
    if missing > 0.2 * max(len(cuts), 1):
        log(f"警告：{missing}/{len(cuts)} 刀没有落在 5 分钟数据的时间范围内，已跳过")

    detected = 0
    try:
        detected = _detect_cut_count(A, B)
    except Exception as e:      # 检测只是校验，失败不阻塞训练
        log(f"警告：5 分钟数据的移架检测失败（{e}），只按 cuts 表切窗")
    if detected and abs(detected - len(used)) > ALIGN_TOLERANCE * len(used):
        log(f"警告：5 分钟数据识别出 {detected} 个刀位窗口，cuts 表可用 {len(used)} 刀，"
            f"两者相差超过 {ALIGN_TOLERANCE:.0%}，请检查时间对齐")

    rows, targets, persist, cut_nos = _sample_windows(A, cfg, used, starts)
    if len(rows) < 20:
        raise RuntimeError(f"可用的刀窗口太少（{len(rows)}），至少需要 20 刀")
    # 5 分钟数据有断档时，窗口目标会全为 NaN：这类样本没有监督信号，直接剔除，
    # 否则会把「缺数据」当成训练样本，或让 holdout 全空导致指标计算失败。
    rows_a, targets_a = np.asarray(rows, dtype=int), np.asarray(targets, dtype=float)
    persist_a, cut_no_a = np.asarray(persist, dtype=float), np.asarray(cut_nos, dtype=int)
    valid = np.isfinite(targets_a).any(axis=1)
    if not valid.all():
        log(f"跳过 {int((~valid).sum())} 个目标窗口（5 分钟数据缺失）")
    rows_a, targets_a, persist_a, cut_no_a = rows_a[valid], targets_a[valid], persist_a[valid], cut_no_a[valid]
    if len(rows_a) < 20:
        raise RuntimeError(f"5 分钟数据覆盖的刀窗口太少（{len(rows_a)}），至少需要 20 刀")
    return Dataset(times=times, A=A, B=B, rows=rows_a, targets=targets_a, persist=persist_a,
                   cut_nos=cut_no_a, cut_from=int(cut_no_a[0]), cut_to=int(cut_no_a[-1]))


# ---------- 特征与训练 ----------
def build_features(A: np.ndarray, B: np.ndarray, times: np.ndarray, cfg: Config,
                   rows: np.ndarray | None = None, burgers: dict | None = None,
                   horizon_min: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """按 zhijia_5min 的 35 个特征构造 (n, C, 35) 与物理基线 (n, C)。"""
    if burgers is None:
        burgers = load_pretrained_params(cfg)["burgers"]
    horizon = float(cfg.hgb.dwell_min if horizon_min is None else horizon_min)
    state_rows = np.arange(3, len(times))
    if len(state_rows) == 0:
        raise ValueError(f"5 分钟数据不足：只有 {len(times)} 行")
    A, B, st = z5._state_at(A, B, times, state_rows)
    idx = np.asarray(rows if rows is not None else state_rows, dtype=np.int64)
    X, p2 = z5._features(st, idx, burgers, horizon)
    return X, p2


def _state_for(ds: Dataset):
    """整个数据集只递推一次循环状态（训练、校准、评估、补训共用）。"""
    if ds.state is None:
        state_rows = np.arange(3, len(ds.times))
        if len(state_rows) == 0:
            raise ValueError(f"5 分钟数据不足：只有 {len(ds.times)} 行")
        _, _, ds.state = z5._state_at(ds.A, ds.B, ds.times, state_rows)
    return ds.state


def dataset_features(ds: Dataset, cfg: Config, burgers: dict, horizon_min: float | None = None,
                     rows: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    horizon = float(cfg.hgb.dwell_min if horizon_min is None else horizon_min)
    idx = ds.rows if rows is None else np.asarray(rows, dtype=np.int64)
    return z5._features(_state_for(ds), idx, burgers, horizon)


def _fit(X: np.ndarray, y: np.ndarray, cfg: Config, quantile: float | None = None, seed: int = 42):
    # HGB 原生支持 NaN 特征，只要求目标是有效值
    h = cfg.hgb
    ok = np.isfinite(y)
    if ok.sum() < 50:
        raise ValueError(f"有效训练样本太少（{int(ok.sum())}）")
    kw = dict(
        learning_rate=float(h.hgb_learning_rate),
        max_iter=int(h.hgb_max_iter),
        max_leaf_nodes=int(h.hgb_max_leaf_nodes),
        min_samples_leaf=int(h.hgb_min_samples_leaf),
        l2_regularization=float(h.hgb_l2),
        random_state=seed,
    )
    if quantile is None:
        model = HistGradientBoostingRegressor(loss="absolute_error", **kw)
    else:
        model = HistGradientBoostingRegressor(loss="quantile", quantile=float(quantile), **kw)
    model.fit(X[ok], y[ok])
    return model


def train_hgb(ds: Dataset, cfg: Config, holdout: int, log=print) -> tuple[HgbBundle, int]:
    """在训练段上拟合物理基线残差；holdout 段用于保形校准。返回 (模型包, 验证起点下标)。"""
    total = len(ds)
    first = total - int(holdout)
    if first < MIN_TRAIN_CUTS:
        raise RuntimeError(f"数据不足：可用 {total} 刀，至少需要 {int(holdout) + MIN_TRAIN_CUTS} 刀")
    params = load_pretrained_params(cfg)
    burgers = params["burgers"]
    features = list(params.get("features") or [])
    X, p2 = dataset_features(ds, cfg, burgers)
    if features and X.shape[-1] != len(features):
        raise RuntimeError(f"特征列数 {X.shape[-1]} 与 params_5min.json 记录的 {len(features)} 不一致，"
                           f"pb_hgb/_features 的列顺序已变动，请同步更新特征定义")
    residual = ds.targets - p2
    mask = np.zeros(total, dtype=bool)
    mask[:first] = True
    idx_tr = np.flatnonzero(mask)
    log(f"pb_hgb 训练样本 {len(idx_tr) * p2.shape[1]}（{first} 刀），验证 {total - first} 刀")

    def flat(a, sel):
        return a[sel].reshape(-1)

    Xf = X.reshape(-1, X.shape[-1])
    sel_tr = np.repeat(mask, X.shape[1])
    reg = _fit(Xf[sel_tr], flat(residual, mask), cfg)
    q10 = _fit(Xf[sel_tr], flat(residual, mask), cfg, quantile=0.1)
    q90 = _fit(Xf[sel_tr], flat(residual, mask), cfg, quantile=0.9)

    bundle = HgbBundle(reg=reg, q10=q10, q90=q90, Q=0.0, burgers=burgers,
                       features=features, n_supports=int(cfg.face.n_supports),
                       dwell_min=float(cfg.hgb.dwell_min), warn=float(cfg.hgb.warn))
    if cfg.hgb.conformal_q is not None:
        bundle.Q = float(cfg.hgb.conformal_q)
        log(f"pb_hgb 保形常数 Q={bundle.Q:.3f} MPa（来自 [hgb].conformal_q）")
    else:
        bundle.Q = _conformal_q(bundle, ds, first)
        log(f"pb_hgb 保形常数 Q={bundle.Q:.3f} MPa（验证段 {total - first} 刀）")
    return bundle, first


def _conformal_q(bundle: HgbBundle, ds: Dataset, first: int) -> float:
    """区间覆盖率目标 80%：在验证段上取 max(下限−实测, 实测−上限, 0) 的 0.8 分位。"""
    if first >= len(ds):
        return 0.0
    X, p2 = dataset_features(ds, _cfg_stub(bundle), bundle.burgers, rows=ds.rows[first:])
    _, lo, hi = bundle.predict(X, p2)
    y = ds.targets[first:]
    ok = np.isfinite(y) & np.isfinite(lo) & np.isfinite(hi)
    if not ok.any():
        return 0.0
    excess = np.maximum(np.maximum(lo - y, y - hi), 0.0)[ok]
    return float(np.quantile(excess, 0.8))


def _cfg_stub(bundle: HgbBundle):
    """dataset_features 只需要 dwell_min；避免把 Config 传进校准函数。"""
    from types import SimpleNamespace
    return SimpleNamespace(hgb=SimpleNamespace(dwell_min=bundle.dwell_min))


def refit_hgb(bundle: HgbBundle, ds: Dataset, cfg: Config, log=print, holdout: int = 0) -> HgbBundle:
    """在训练段上重训 HGB（无 partial_fit，语义同 rf_lstm 的 refit：全量重训）。

    holdout > 0 时最后 holdout 刀**不参与训练**，只用它们重算保形常数 Q——
    否则 Q 是在模型已经见过的数据上算的，“80% 覆盖率”会偏乐观。
    """
    h = int(max(0, min(int(holdout), len(ds) - MIN_TRAIN_CUTS)))
    fit_n = len(ds) - h
    X, p2 = dataset_features(ds, cfg, bundle.burgers, rows=ds.rows[:fit_n])
    residual = ds.targets[:fit_n] - p2
    Xf = X.reshape(-1, X.shape[-1])
    log(f"pb_hgb 用前 {fit_n} 刀补训" + (f"（保留最近 {h} 刀校准 Q）" if h else ""))
    new = HgbBundle(
        reg=_fit(Xf, residual.reshape(-1), cfg),
        q10=_fit(Xf, residual.reshape(-1), cfg, quantile=0.1),
        q90=_fit(Xf, residual.reshape(-1), cfg, quantile=0.9),
        Q=bundle.Q, burgers=bundle.burgers, features=bundle.features,
        n_supports=bundle.n_supports, dwell_min=bundle.dwell_min, warn=bundle.warn,
        horizon_scale=bundle.horizon_scale,
    )
    if cfg.hgb.conformal_q is not None:
        new.Q = float(cfg.hgb.conformal_q)
    elif h:
        new.Q = _conformal_q(new, ds, fit_n)
        log(f"pb_hgb 保形常数 Q={new.Q:.3f} MPa（补训后重算，验证段 {h} 刀）")
    return new


# ---------- 评估与推理 ----------
def evaluate_on(bundle: HgbBundle, ds: Dataset, first: int, cfg: Config) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """逐刀一步预测（只用刀停留内最后一个时刻），返回 (实测, 预测, 沿用上一刀) 展平数组。"""
    if first >= len(ds):
        return np.array([]), np.array([]), np.array([])
    X, p2 = dataset_features(ds, cfg, bundle.burgers, horizon_min=bundle.dwell_min, rows=ds.rows[first:])
    values, _, _ = bundle.predict(X, p2)
    return ds.targets[first:].reshape(-1), values.reshape(-1), ds.persist[first:].reshape(-1)


def predict_next_cut(A: np.ndarray, B: np.ndarray, times: np.ndarray, bundle: HgbBundle,
                     cfg: Config) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """用截至最后一个时刻的数据预测「下一刀」172 架压力，返回 (values, lo, hi)，各 172 维。"""
    A, B = np.asarray(A, dtype=float), np.asarray(B, dtype=float)
    if A.shape != B.shape:
        raise ValueError("A、B 的形状必须相同（时刻数, 支架数）")
    if A.shape[0] < STATE_MIN_ROWS:
        raise ValueError(f"5 分钟数据不足：只有 {A.shape[0]} 行（至少 {STATE_MIN_ROWS} 行）")
    if A.shape[1] != int(bundle.n_supports):
        raise ValueError(f"模型按 {bundle.n_supports} 架训练，输入为 {A.shape[1]} 架")
    X, p2 = build_features(A, B, times, cfg, rows=np.array([A.shape[0] - 1]), burgers=bundle.burgers,
                           horizon_min=bundle.dwell_min)
    values, lo, hi = bundle.predict(X, p2)
    return values[0], lo[0], hi[0]


def package_info(bundle: HgbBundle) -> dict:
    """写进 params_hgb.json 的字段。"""
    return {"burgers": bundle.burgers, "Q": bundle.Q, "n_supports": bundle.n_supports,
            "features": bundle.features, "feature_hash": feature_hash(bundle.features),
            "dwell_min": bundle.dwell_min, "warn": bundle.warn,
            "horizon_scale": bundle.horizon_scale}
