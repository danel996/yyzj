"""平台层识别：CutTracker（刀号/状态）、识别器扫描与加载、模型版本解析。

具体判刀实现在顶层 recognizers/<id>/ 插件里。
"""
from .tracker import CutTracker
from . import plugins

__all__ = ["CutTracker", "plugins"]
