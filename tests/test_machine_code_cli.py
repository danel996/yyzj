# -*- coding: utf-8 -*-
"""独立机器码程序：不经过 run.py。"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_machine_code_standalone_script():
    result = subprocess.run(
        [sys.executable, "scripts/machine_code.py"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().startswith("YYZJ-MC-")
