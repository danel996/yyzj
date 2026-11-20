"""算法注册表门面。

真正的算法清单位于 ``algorithms/registry.py``；核心代码只通过本模块读取，
不再写死任何算法名。新增算法时只改算法包和 registry，不需要改这里。
"""
from __future__ import annotations

import math

from algorithms.registry import (ALGORITHM_SPECS, ALGORITHMS, DEFAULT_ALGORITHM,
                                 AlgorithmSpec, FilePattern, spec_of, title)

DEFAULT_MAIN = DEFAULT_ALGORITHM

__all__ = [
    "ALGORITHM_SPECS", "ALGORITHMS", "DEFAULT_ALGORITHM", "DEFAULT_MAIN",
    "AlgorithmSpec", "FilePattern", "is_valid_value", "spec_of", "title",
    "validity_report",
]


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
    """返回一刀数据在指定算法口径下的有效/无效支架明细。"""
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
