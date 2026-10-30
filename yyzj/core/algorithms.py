"""算法注册表与统一推理协议。

两个算法同级、各自独立版本管理：

    rf_lstm  随机森林–长短期记忆网络堆叠集成回归模型（rf_lstm/models.py 的 Ensemble）
    pb_hgb   物理基线+HGB修正模型（pb_hgb/ + yyzj/core/pb_hgb_model.py）

统一协议按“目标刀”定义，而不是按数组签名定义：两个算法吃的数据形状完全不同
（rf_lstm 吃按刀的 V/dt 矩阵，pb_hgb 吃 5 分钟双通道 A/B），数据取用留在各自适配器内，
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

# 显示名称（界面术语以 docs/界面术语表.md 为准；代码、库字段仍用 rf_lstm / pb_hgb）
ALGORITHMS = {
    "rf_lstm": "随机森林–长短期记忆网络堆叠集成回归模型",
    "pb_hgb": "物理基线+HGB修正模型",
}
DEFAULT_MAIN = "rf_lstm"


def title(algorithm: str) -> str:
    """算法显示名称；未注册的算法原样返回，避免旧记录显示为空。"""
    return ALGORITHMS.get(algorithm, algorithm)


class P5Unavailable(RuntimeError):
    """5 分钟数据不足以覆盖目标刀；服务层据此把该算法曲线置空，不阻塞其他算法。"""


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


@dataclass
class HgbPredictor:
    """pb_hgb 适配器：取覆盖到 base_cut 的 5 分钟双通道矩阵，预测下一刀刀内最大压力。"""

    cfg: Config
    db: Db
    model: object
    version: str
    algorithm: str = "pb_hgb"

    # 不使用“刀窗口”特征；保留属性只为满足统一协议
    lags: int = 0
    # 最近一次推理的锚点口径：next_cut（下一刀起点之前）/ latest（截至最新一行）
    anchor: str = "latest"

    def __post_init__(self):
        h, f = self.cfg.hgb, self.cfg.face
        if abs(float(h.jie_m) - float(f.step_m)) > 1e-9:
            raise ValueError(f"[hgb].jie_m={h.jie_m} 与 [face].step_m={f.step_m} 不一致，请改成同一个值")
        n = int(getattr(self.model, "n_supports", f.n_supports))
        if n != int(f.n_supports):
            raise ValueError(f"pb_hgb 模型按 {n} 架训练，与 [face].n_supports={f.n_supports} 不一致")

    def predict_for_cut(self, base_cut: int) -> tuple[np.ndarray, np.ndarray | None, np.ndarray | None]:
        from yyzj.core import pb_hgb_model

        cut = self.db.get_cut(self.cfg.face.id, int(base_cut))
        if cut is None:
            raise RuntimeError(f"库里没有第 {base_cut} 刀，无法预测下一刀")
        if not cut.get("cut_time"):
            raise P5Unavailable("第 {0} 刀缺少进刀时间，无法对齐 5 分钟数据".format(base_cut))
        base_ts = pb_hgb_model.parse_time(cut["cut_time"])
        times, A, B = self.db.p5_pair(self.cfg.face.id)
        if A is None or B is None:
            raise P5Unavailable("缺 5 分钟数据：A/B 通道未导入")
        if len(times) == 0:
            raise P5Unavailable("缺 5 分钟数据（尚未执行 p5-import 或仿真未写 p5）")
        # 锚点：下一刀真正开始前的最后一行（与训练 build_dataset 的 s1 - 1 一致）。
        # 下一刀还没开始（识别不出新起点）时退化为“用截至此刻的全部数据”。
        starts = self.db.p5_cut_starts(self.cfg.face.id)
        later = starts[starts > np.datetime64(base_ts)] if len(starts) else []
        if len(later):
            mask = times < later[0]
            times, A, B = times[mask], A[mask], B[mask]
            self.anchor = "next_cut"
        else:
            self.anchor = "latest"
        if len(times) == 0:
            raise P5Unavailable("缺 5 分钟数据（没有落在第 {0} 刀之后、下一刀之前的数据）".format(base_cut))
        last = times[-1]
        if last < base_ts:
            raise P5Unavailable(f"缺 5 分钟数据（截止 {pb_hgb_model.format_time(last)}，"
                                f"未覆盖第 {base_cut} 刀 {cut['cut_time']}）")
        values, lo, hi = pb_hgb_model.predict_next_cut(A, B, times, self.model, self.cfg)
        return values, lo, hi


def load_predictor(algorithm: str, models_dir, version: str, db: Db, cfg: Config):
    """按算法分派到该算法包内的 bundle.load()，返回 (predictor, meta)。"""
    from yyzj.core import bundle_hgb
    from rf_lstm import bundle

    if algorithm == "rf_lstm":
        ens, meta = bundle.load(models_dir, version)
        return RfLstmPredictor(cfg=cfg, db=db, ens=ens, version=version), meta
    if algorithm == "pb_hgb":
        model, meta = bundle_hgb.load(models_dir, version)
        return HgbPredictor(cfg=cfg, db=db, model=model, version=version), meta
    raise KeyError(f"未注册的算法：{algorithm}")


def enabled_algorithms(cfg: Config) -> list[str]:
    """配置里启用的算法（顺序即面板默认顺序），过滤掉未注册的名字并去重。"""
    names = dict.fromkeys(cfg.algorithm.resolved())
    return [a for a in names if a in ALGORITHMS]
