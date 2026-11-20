"""算法导出配置：平台唯一需要维护的算法清单。

外部研究者每个算法只交付一个自包含的 ``main.py``（不依赖 ``yyzj``）；
平台开发者按 ``bundle.py`` / ``features.py`` / ``plugin.py`` 规范集成后，
在本文件登记一条 ``AlgorithmSpec``。核心代码只读这份配置，不再写死算法名。

新增算法时：
1. 在 ``algorithms/<name>/`` 放研究入口 ``main.py`` 和集成模块；
2. 在本文件增加一条 ``AlgorithmSpec``；
3. 如需新的参数 section，在 ``yyzj/config.py`` 增加对应 dataclass，
   并让 ``config_section`` / ``config_class`` 指向它。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass


@dataclass(frozen=True)
class FilePattern:
    """按 ``meta.json`` 里的数量生成动态文件名，例如 PINN 的 ``member_0.pt``。"""

    template: str
    count_key: str
    default_count: int = 0


@dataclass(frozen=True)
class AlgorithmSpec:
    """一个算法的静态元数据；具体训练/推理由包内 ``plugin.py`` 提供。"""

    name: str
    title: str
    package: str
    # 全局/按面参数 section；``config_class`` 为 ``yyzj.config`` 中的 dataclass 路径。
    config_section: str
    config_class: str
    required_files: tuple[str, ...]
    strip_files: tuple[str, ...]
    file_patterns: tuple[FilePattern, ...] = ()
    approved_only: bool = False
    auto_train: bool = True
    default_enabled: bool = True
    # 面板/接口遍历顺序，数字小的在前。
    order: int = 0
    # 只读的有效值口径：与各算法训练时的 mask 保持一致，用于质检报告/审计。
    valid_min: float = 0.0
    valid_min_inclusive: bool = True
    valid_max: float | None = None
    valid_max_inclusive: bool = True
    # 初始训练的最低审核通过刀数；配置键存在时优先读配置（保持可调）。
    min_approved_cuts: int = 0
    min_approved_cuts_config: str | None = None
    # 部署打包时相对算法包目录排除的路径/通配符。
    package_exclude: tuple[str, ...] = ()

    def load_plugin(self):
        """导入算法包内的 plugin 模块（延迟导入，避免加载未启用算法的依赖）。"""
        return importlib.import_module(f"{self.package}.plugin")


# 顺序即默认展示/遍历顺序。
_SPECS = (
    AlgorithmSpec(
        name="RF_LSTM",
        title="随机森林–长短期记忆网络堆叠集成回归模型",
        package="algorithms.rf_lstm",
        config_section="train",
        config_class="yyzj.config:TrainCfg",
        required_files=("rf.joblib", "lstm.keras", "meta.json"),
        strip_files=("rf.joblib", "lstm.keras", "cdf.png"),
        # 训练上下文用 matrix_from_cuts(training=True)，非审核通过的刀本来就会被置空；
        # 显式只取审核通过的刀，避免 bootstrap 的验证窗口落在整段待审数据上（0 样本）。
        approved_only=True,
        order=1,
        valid_min=5.0,
        valid_max=60.0,
    ),
    AlgorithmSpec(
        name="LightGBM",
        title="轻量级梯度提升树",
        package="algorithms.lightgbm",
        config_section="lightgbm",
        config_class="yyzj.config:LightGbmCfg",
        required_files=("point.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("point.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
        order=2,
        # LightGBM 训练口径：pressure >= 10 有效，无上限。
        valid_min=10.0,
    ),
    AlgorithmSpec(
        name="PB_HGB",
        title="物理基线+HGB修正模型",
        package="algorithms.pb_hgb",
        config_section="pb_hgb",
        config_class="yyzj.config:PbHgbCfg",
        required_files=("hgb.joblib", "low.joblib", "high.joblib", "meta.json"),
        strip_files=("hgb.joblib", "low.joblib", "high.joblib", "cdf.png"),
        approved_only=True,
        order=3,
        valid_min=5.0,
        valid_max=60.0,
        package_exclude=("shuju", "models/*.joblib", "*.csv"),
    ),
    AlgorithmSpec(
        name="PINN",
        title="物理信息神经网络",
        package="algorithms.pinn",
        config_section="pinn",
        config_class="yyzj.config:PinnCfg",
        # 实际成员数按 meta.json 的 members 动态生成，见 bundle.required_files。
        required_files=("scaler.joblib", "meta.json"),
        strip_files=("scaler.joblib", "cdf.png"),
        file_patterns=(FilePattern("member_{i}.pt", "members", default_count=3),),
        approved_only=True,
        order=4,
        valid_min=0.0,
        valid_min_inclusive=False,
        min_approved_cuts=100,
        min_approved_cuts_config="pinn.min_cuts",
        package_exclude=("outputs", "artifacts/cache/preproc_*.npz"),
    ),
)


def _validate_specs(specs: tuple[AlgorithmSpec, ...]) -> None:
    seen: set[str] = set()
    for spec in specs:
        if not spec.name.isidentifier():
            raise ValueError(f"算法名必须是合法 Python 标识符（会生成配置字段）：{spec.name!r}")
        if spec.name in seen:
            raise ValueError(f"算法重复登记：{spec.name}")
        seen.add(spec.name)


_validate_specs(_SPECS)
_ORDERED_SPECS = sorted(_SPECS, key=lambda spec: (spec.order, spec.name))
ALGORITHM_SPECS: dict[str, AlgorithmSpec] = {spec.name: spec for spec in _ORDERED_SPECS}
ALGORITHMS: dict[str, str] = {spec.name: spec.title for spec in _ORDERED_SPECS}
DEFAULT_ALGORITHM = "RF_LSTM"
if DEFAULT_ALGORITHM not in ALGORITHM_SPECS:
    raise ValueError(f"默认算法未登记：{DEFAULT_ALGORITHM}")


def spec_of(algorithm: str) -> AlgorithmSpec:
    """按算法名取元数据；未注册时抛 KeyError。"""
    try:
        return ALGORITHM_SPECS[algorithm]
    except KeyError:
        raise KeyError(f"未注册的算法：{algorithm}") from None


def title(algorithm: str) -> str:
    """算法显示名称；未注册的算法原样返回，避免旧记录显示为空。"""
    return ALGORITHMS.get(algorithm, algorithm)
