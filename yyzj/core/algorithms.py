"""算法注册表与统一推理协议。

当前注册的算法：

    rf_lstm  随机森林–长短期记忆网络堆叠集成回归模型（rf_lstm/models.py 的 Ensemble）

统一协议按“目标刀”定义，而不是按数组签名定义：数据取用留在算法适配器内，
服务层只按 base_cut 调用 ``predict_for_cut``。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from yyzj.config import Config
from yyzj.core import data
from yyzj.storage.db import Db
from rf_lstm import features as fe

# 显示名称（界面术语以 docs/界面术语表.md 为准；代码、库字段仍用 rf_lstm）
ALGORITHMS = {
    "rf_lstm": "随机森林–长短期记忆网络堆叠集成回归模型",
}
DEFAULT_MAIN = "rf_lstm"


def title(algorithm: str) -> str:
    """算法显示名称；未注册的算法原样返回，避免旧记录显示为空。"""
    return ALGORITHMS.get(algorithm, algorithm)


class Predictor(Protocol):
    algorithm: str
    version: str
    lags: int

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        """返回 (values[172], lo[172]|None, hi[172]|None)，一律是第 base_cut+1 刀、MPa。"""
        ...


@dataclass
class RfLstmPredictor:
    """rf_lstm 适配器：按刀取最近 INFER_WINDOW 刀，调 Ensemble.predict_next。"""

    cfg: Config
    db: Db
    ens: object
    version: str
    algorithm: str = "rf_lstm"

    @property
    def lags(self) -> int:
        return int(self.ens.lags)

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        return self.predict_horizons(base_cut, 1)[0], None, None

    def predict_horizons(self, base_cut: int, horizon: int) -> np.ndarray:
        """从 base_cut 起递推预测之后 horizon 刀，返回 (horizon, S)。

        多步递推只用于工作面压力分布的「未来第 10/20/30 刀」；数据窗口与
        predict_for_cut 一致，只是 horizon > 1 时在 Ensemble 内部逐刀递推。
        """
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


def load_predictor(algorithm: str, models_dir, version: str, db: Db, cfg: Config):
    """按算法分派到该算法包内的 bundle.load()，返回 (predictor, meta)。"""
    from rf_lstm import bundle

    if algorithm == "rf_lstm":
        ens, meta = bundle.load(models_dir, version)
        return RfLstmPredictor(cfg=cfg, db=db, ens=ens, version=version), meta
    raise KeyError(f"未注册的算法：{algorithm}")


def enabled_algorithms(cfg: Config) -> list[str]:
    """配置里启用的算法（顺序即面板默认顺序），过滤掉未注册的名字并去重。"""
    names = dict.fromkeys(cfg.algorithm.resolved())
    return [a for a in names if a in ALGORITHMS]
