"""算法注册表与统一推理协议。

算法具体实现留在各自目录的 `plugin.py`：
    RF_LSTM/plugin.py
    LightGBM/plugin.py
    PINN/plugin.py
    PB_HGB/plugin.py

统一协议按“目标刀”定义，服务层只按 base_cut 调用 `predict_for_cut`，
多步曲面调用 `predict_horizons`。新增算法步骤见 `docs/算法接入指南.md`。
"""
from __future__ import annotations

from typing import Protocol

import numpy as np

from yyzj.config import Config
from yyzj.core import bundle
from yyzj.core.algorithm_spec import ALGORITHM_SPECS, ALGORITHMS, DEFAULT_MAIN, spec_of, title
from yyzj.storage.db import Db

__all__ = [
    "ALGORITHMS", "ALGORITHM_SPECS", "DEFAULT_MAIN", "Predictor", "enabled_algorithms",
    "load_predictor", "primary_algorithm", "smoke_check", "spec_of", "title",
]


class Predictor(Protocol):
    algorithm: str
    version: str
    lags: int

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        """返回 (values[172], lo[172]|None, hi[172]|None)，一律是第 base_cut+1 刀、MPa。"""
        ...

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        """返回 (horizon, S) 的未来多刀预测，用于工作面压力分布曲面。"""
        ...


def load_predictor(algorithm: str, models_dir, version: str, db: Db, cfg: Config):
    """按算法加载版本包并构造预测器；新算法无需修改本函数。"""
    plugin = spec_of(algorithm).load_plugin()
    model, meta = plugin.load(models_dir, version)
    return plugin.make_predictor(cfg, db, model, version), meta


def enabled_algorithms(cfg: Config) -> list[str]:
    """配置里启用的算法（顺序即面板默认顺序），过滤掉未注册的名字并去重。"""
    names = dict.fromkeys(cfg.algorithm.resolved())
    return [a for a in names if a in ALGORITHMS]


def primary_algorithm(cfg: Config) -> str:
    """顶层预测/告警/评分使用的主算法。

    优先使用 `[algorithm].primary`；如果它未注册或未启用，回退到本面第一个
    启用算法；再没有就回退 DEFAULT_MAIN。这样 RF_LSTM 被关掉时不会静默
    产生空 top-level values。
    """
    enabled = enabled_algorithms(cfg)
    configured = str(getattr(cfg.algorithm, "primary", "") or DEFAULT_MAIN)
    if configured in enabled:
        return configured
    return enabled[0] if enabled else DEFAULT_MAIN


def smoke_check(cfg: Config, db: Db, algorithm: str, version: str) -> None:
    """版本上线前的冒烟：版本包校验 + 加载 + 对库内最后一刀做一次预测。失败抛 RuntimeError。

    必须在 activate_version 之前调用：先验证再切换，失败时旧版本继续服务，不需要回滚。
    """
    ok, reason = bundle.validate(cfg.models_dir, version, cfg, algorithm)
    if not ok:
        raise RuntimeError(f"版本包校验失败：{reason}")
    plugin = spec_of(algorithm).load_plugin()
    try:
        model, _ = plugin.load(cfg.models_dir, version)
        predictor = plugin.make_predictor(cfg, db, model, version)
        values = predictor.predict_for_cut(db.max_cut(cfg.face.id))[0]
    except Exception as exc:
        raise RuntimeError(f"冒烟预测失败：{exc}") from exc
    if len(values) != int(cfg.face.n_supports):
        raise RuntimeError(f"冒烟预测返回 {len(values)} 个支架，与配置 {cfg.face.n_supports} 不一致")
    bad = [v for v in values if v is None or v != v]
    if len(bad) == len(values):
        raise RuntimeError("冒烟预测全部为空值")
