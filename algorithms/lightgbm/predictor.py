"""LightGBM 推理适配器。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from yyzj.config import Config
from yyzj.storage.db import Db


@dataclass
class LightGbmPredictor:
    cfg: Config
    db: Db
    model: object
    version: str
    algorithm: str = "LightGBM"
    lags: int = 31

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        from algorithms.lightgbm import adapter

        return adapter.predict_for_cut(self.cfg, self.db, self.model, int(base_cut))

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        from algorithms.lightgbm import adapter

        return adapter.predict_horizons(self.cfg, self.db, self.model, int(base_cut), int(horizon))
