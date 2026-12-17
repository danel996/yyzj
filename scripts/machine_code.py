# -*- coding: utf-8 -*-
"""独立机器码程序（源码入口）：现场申请序列号时只需运行它，不经过 run.py。

deploy 包发布的是由 tools/build_machine_code_exe.py 编出的独立 yyzj-machine-code.exe，
不需要 Python/pixi；本脚本保留给开发机源码调试与单元测试。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yyzj.license import machine_code

if __name__ == "__main__":
    print(machine_code())
