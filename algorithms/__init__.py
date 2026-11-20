"""算法集成包。

每个算法一个子包，保留自包含的 ``main.py`` 研究入口和独立 pixi 环境；
平台侧通过 ``registry.py`` 的显式清单加载 ``plugin.py``。
"""
from algorithms.registry import (ALGORITHM_SPECS, ALGORITHMS, DEFAULT_ALGORITHM,
                                 AlgorithmSpec, FilePattern, spec_of, title)

__all__ = [
    "ALGORITHM_SPECS", "ALGORITHMS", "DEFAULT_ALGORITHM", "AlgorithmSpec",
    "FilePattern", "spec_of", "title",
]
