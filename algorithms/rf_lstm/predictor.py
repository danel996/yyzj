"""RF_LSTM 推理适配器：按刀取最近 INFER_WINDOW 刀，调 Ensemble.predict_next。"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from algorithms.rf_lstm import features as fe
from yyzj.config import Config
from yyzj.core import data
from yyzj.storage.db import Db


@dataclass
class RfLstmPredictor:
    cfg: Config
    db: Db
    ens: object
    version: str
    algorithm: str = "RF_LSTM"

    @property
    def lags(self) -> int:
        return int(self.ens.lags)

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        return self.predict_horizons(base_cut, 1)[0], None, None

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        """从 base_cut 起递推预测之后 horizon 刀，返回 (horizon, S)。"""
        if horizon < 1:
            raise ValueError("horizon 必须 >= 1")
        cuts = self.db.prev_cuts(self.cfg.face.id, int(base_cut) + 1, fe.INFER_WINDOW)
        if len(cuts) < self.lags:
            raise RuntimeError(f"历史数据不足：需要 {self.lags} 刀，当前 {len(cuts)} 刀")
        V, dt, inv = data.matrix_from_cuts(cuts, self.cfg, training=False)
        return np.asarray(self.ens.predict_next(V, dt, int(horizon), inv=inv), dtype=float)

    def predict_history(self, history: list[dict], horizon: int = 1) -> np.ndarray:
        """只给「若干刀 × 172 值」时的推理入口（POST /predict 的 history 入参）。"""
        rows = [{"values": h["values"], "cut_time": h.get("cut_time"), "status": "approved", "excluded": []}
                for h in history]
        if len(rows) < self.lags:
            raise ValueError(f"history 至少需要 {self.lags} 刀")
        V, dt, inv = data.matrix_from_cuts(rows, self.cfg, training=False)
        return self.ens.predict_next(V, dt, horizon, inv=inv)
