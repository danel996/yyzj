"""算法注册表与统一推理协议。

算法具体实现留在各自目录的 `plugin.py`：
    algorithms/rf_lstm/plugin.py
    algorithms/lightgbm/plugin.py
    algorithms/pinn/plugin.py
    algorithms/pb_hgb/plugin.py

统一协议按“目标刀”定义，服务层只按 base_cut 调用 `predict_for_cut`，
多步曲面调用 `predict_horizons`。新增算法步骤见 `docs/算法接入指南.md`。
"""
from __future__ import annotations

from typing import Protocol

import numpy as np

from yyzj.config import Config
from yyzj.core.algorithm_spec import ALGORITHM_SPECS, ALGORITHMS, DEFAULT_MAIN, spec_of, title
from yyzj.storage.db import Db

__all__ = [
    "ALGORITHMS", "ALGORITHM_SPECS", "DEFAULT_MAIN", "Predictor", "enabled_algorithms",
    "load_predictor", "primary_algorithm", "spec_of", "title",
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
    启用算法；再没有就回退 DEFAULT_MAIN。这样默认算法被关掉时不会静默
    产生空 top-level values。
    """
    enabled = enabled_algorithms(cfg)
    configured = str(getattr(cfg.algorithm, "primary", "") or DEFAULT_MAIN)
    if configured in enabled:
        return configured
    return enabled[0] if enabled else DEFAULT_MAIN
