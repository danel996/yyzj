"""算法注册表元数据。

新增算法只需：
1. 在独立目录下实现 `plugin.py`（统一接口见 `docs/算法接入指南.md`）；
2. 在本文件增加一条 `AlgorithmSpec`；
3. 在全局配置 `algorithm` section 增加开关、在前端 `constants/screen.ts` 增加显示名（可选）。
"""
from __future__ import annotations

import importlib
import math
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
    # 只读的有效值口径：与各算法训练时的 mask 保持一致，用于质检报告/审计。
    # 默认值保持向后兼容；真正启用该口径的算法显式写出上下限。
    valid_min: float = 0.0
    valid_min_inclusive: bool = True
    valid_max: float | None = None
    valid_max_inclusive: bool = True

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
        valid_min=5.0,
        valid_max=60.0,
    ),
    "LightGBM": AlgorithmSpec(
        name="LightGBM",
        title="轻量级梯度提升树",
        package="LightGBM",
        required_files=("point.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("point.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
        # LightGBM 训练口径：pressure >= 10 有效，无上限。
        valid_min=10.0,
    ),
    "PB_HGB": AlgorithmSpec(
        name="PB_HGB",
        title="物理基线+HGB修正模型",
        package="PB_HGB",
        required_files=("hgb.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("hgb.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
        valid_min=5.0,
        valid_max=60.0,
    ),
    "PINN": AlgorithmSpec(
        name="PINN",
        title="物理信息神经网络",
        package="PINN",
        # 实际成员数按 meta.json 的 members 动态检查（见 core/bundle.required_files）
        required_files=("member_0.pt", "member_1.pt", "member_2.pt", "scaler.joblib", "meta.json"),
        strip_files=("member_0.pt", "member_1.pt", "member_2.pt", "scaler.joblib", "cdf.png"),
        approved_only=True,
        auto_train=True,
        # PINN 训练口径：只剔除 p<=0，无上限。
        valid_min=0.0,
        valid_min_inclusive=False,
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


def is_valid_value(value, algorithm: str) -> bool:
    """按算法的只读有效口径判断单个读数；None/非数字/NaN 一律无效。"""
    spec = spec_of(algorithm)
    if value is None:
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(number):
        return False
    if spec.valid_min_inclusive:
        if number < spec.valid_min:
            return False
    elif number <= spec.valid_min:
        return False
    if spec.valid_max is not None:
        if spec.valid_max_inclusive:
            if number > spec.valid_max:
                return False
        elif number >= spec.valid_max:
            return False
    return True


def validity_report(values, algorithm: str) -> dict:
    """返回一刀数据在指定算法口径下的有效/无效支架明细。

    只读、不修改训练实现；用于在 `qc.algorithm_validity` 和日志里解释
    “为什么同一刀在 RF_LSTM 有效、在 LightGBM 却无效”。
    """
    spec = spec_of(algorithm)
    invalid: list[int] = []
    total = 0
    for index, value in enumerate(values if values is not None else []):
        total += 1
        if not is_valid_value(value, algorithm):
            invalid.append(index + 1)
    return {
        "algorithm": algorithm,
        "total": total,
        "valid": total - len(invalid),
        "invalid": invalid,
        "min": spec.valid_min,
        "min_inclusive": spec.valid_min_inclusive,
        "max": spec.valid_max,
        "max_inclusive": spec.valid_max_inclusive,
    }
