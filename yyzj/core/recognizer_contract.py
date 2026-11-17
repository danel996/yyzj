"""切刀识别内核的输入契约常量。

这些值属于算法参数，不随工作面配置变化；训练器写入模型 meta、识别内核
启动时校验，避免“模型按 5 分钟 bin 训练、现场却用 10 分钟判断周期”这类
时间语义错配。
"""
from __future__ import annotations

# 每个判断周期保留的快照数量：80 个 5 分钟周期 ≈ 400 分钟。
RECOGNIZER_BINS_WINDOW = 80

# 预热所需的判断周期数量：特征最多回看 24 个周期，36 是保留的安全余量。
RECOGNIZER_WARMUP_BINS = 36

# 预热的技术下限；低于该值时模型特征无法完整构造。
RECOGNIZER_MIN_WARMUP_BINS = 25
