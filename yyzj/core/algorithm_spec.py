"""算法注册表元数据。

新增算法只需：
1. 在独立目录下实现 `plugin.py`（统一接口见 `docs/算法接入指南.md`）；
2. 在本文件增加一条 `AlgorithmSpec`；
3. 在 `config.toml [algorithm]` 增加开关、在前端 `constants/screen.ts` 增加显示名（可选）。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass

DEFAULT_MAIN = "RF_LSTM"


@dataclass(frozen=True)
class AlgorithmSpec:
    """一个算法的静态元数据；具体训练/推理由包内 `plugin.py` 提供。"""

    name: str
    title: str
    package: str
    required_files: tuple[str, ...]
    strip_files: tuple[str, ...]
    approved_only: bool = False
    auto_train: bool = True

    def load_plugin(self):
        """导入算法包内的 plugin 模块（延迟导入，避免加载未启用算法的依赖）。"""
        return importlib.import_module(f"{self.package}.plugin")


ALGORITHM_SPECS: dict[str, AlgorithmSpec] = {
    "RF_LSTM": AlgorithmSpec(
        name="RF_LSTM",
        title="随机森林–长短期记忆网络堆叠集成回归模型",
        package="RF_LSTM",
        required_files=("rf.joblib", "lstm.keras", "meta.json"),
        strip_files=("rf.joblib", "lstm.keras", "cdf.png"),
        # 训练上下文用 matrix_from_cuts(training=True)，非审核通过的刀本来就会被置空；
        # 显式只取审核通过的刀，避免 bootstrap 的验证窗口落在整段待审数据上（0 样本）。
        approved_only=True,
    ),
    "LightGBM": AlgorithmSpec(
        name="LightGBM",
        title="轻量级梯度提升树",
        package="LightGBM",
        required_files=("point.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("point.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
    ),
    "PINN": AlgorithmSpec(
        name="PINN",
        title="物理信息神经网络",
        package="PINN",
        required_files=("member_0.pt", "member_1.pt", "member_2.pt", "scaler.joblib", "meta.json"),
        strip_files=("member_0.pt", "member_1.pt", "member_2.pt", "scaler.joblib", "cdf.png"),
        approved_only=True,
        auto_train=False,
    ),
    "PB_HGB": AlgorithmSpec(
        name="PB_HGB",
        title="物理基线+HGB修正模型",
        package="PB_HGB",
        required_files=("hgb.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("hgb.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
    ),
}

ALGORITHMS: dict[str, str] = {name: spec.title for name, spec in ALGORITHM_SPECS.items()}


def spec_of(algorithm: str) -> AlgorithmSpec:
    """按算法名取元数据；未注册时抛 KeyError。"""
    try:
        return ALGORITHM_SPECS[algorithm]
    except KeyError:
        raise KeyError(f"未注册的算法：{algorithm}") from None


def title(algorithm: str) -> str:
    """算法显示名称；未注册的算法原样返回，避免旧记录显示为空。"""
    return ALGORITHMS.get(algorithm, algorithm)
