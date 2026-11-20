"""PINN 推理适配器。"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from yyzj.config import Config
from yyzj.storage.db import Db


@dataclass
class PinnPredictor:
    cfg: Config
    db: Db
    model: object
    version: str
    algorithm: str = "PINN"
    lags: int = 8
    _models: list = field(default_factory=list, init=False, repr=False)

    def __post_init__(self):
        from algorithms.pinn import adapter

        self._models = adapter.make_models(self.model)

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        from algorithms.pinn import adapter

        return adapter.predict_for_cut(self.cfg, self.db, self.model, int(base_cut),
                                       models=self._models)

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        from algorithms.pinn import adapter

        return adapter.predict_horizons(self.cfg, self.db, self.model, int(base_cut),
                                        int(horizon), models=self._models)
