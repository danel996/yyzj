"""PB_HGB 推理适配器：按刀取截至基准刀的全部历史，调 HgbBundle.predict_next。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from yyzj.config import Config
from yyzj.core import data
from yyzj.storage.db import Db


@dataclass
class PbHgbPredictor:
    cfg: Config
    db: Db
    model: object
    version: str
    algorithm: str = "PB_HGB"

    @property
    def lags(self) -> int:
        return int(self.model.lags)

    def _matrix(self, base_cut: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """截至 base_cut 的全部历史刀（物理基线 EWMA 使用无限记忆）。"""
        cuts = self.db.list_cuts(self.cfg.face.id, to_cut=int(base_cut), limit=10 ** 6)
        if len(cuts) <= self.lags:
            raise RuntimeError(f"历史数据不足：需要至少 {self.lags + 1} 刀，当前 {len(cuts)} 刀")
        return data.matrix_from_cuts(cuts, self.cfg, training=False)

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        V, dt, inv = self._matrix(base_cut)
        values, lo, hi = self.model.predict_next(V, dt, 1, inv=inv)
        return values[0], lo[0], hi[0]

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        """从 base_cut 起递推预测之后 horizon 刀，返回 (horizon, S)。"""
        if horizon < 1:
            raise ValueError("horizon 必须 >= 1")
        V, dt, inv = self._matrix(base_cut)
        return np.asarray(self.model.predict_next(V, dt, int(horizon), inv=inv)[0], dtype=float)

    def predict_history(self, history: list[dict], horizon: int = 1) -> np.ndarray:
        """只给「若干刀 × 172 值」时的推理入口（POST /predict 的 history 入参）。"""
        rows = [{"values": h["values"], "cut_time": h.get("cut_time"), "status": "approved", "excluded": []}
                for h in history]
        if len(rows) <= self.lags:
            raise ValueError(f"history 至少需要 {self.lags + 1} 刀")
        V, dt, inv = data.matrix_from_cuts(rows, self.cfg, training=False)
        return self.model.predict_next(V, dt, horizon, inv=inv)[0]
