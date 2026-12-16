# -*- coding: utf-8 -*-
"""独立机器码程序：现场申请序列号时只需运行它，不经过 run.py。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yyzj.license import machine_code

if __name__ == "__main__":
    print(machine_code())
