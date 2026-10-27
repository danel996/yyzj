"""40109 工作面矿压预测系统。"""
import sys

# Windows 控制台默认 GBK，统一 UTF-8 输出避免中文乱码
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
