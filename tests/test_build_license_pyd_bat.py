# -*- coding: utf-8 -*-
"""维护者脚本在无 Cython/MSVC 环境下应明确失败，不留裸 traceback。"""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

BLOCK_CYTHON = """import sys, importlib.abc
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "Cython" or fullname.startswith("Cython."):
            raise ImportError("Cython blocked in test")
        return None
sys.meta_path.insert(0, Block())
"""


def test_build_pyd_bat_fails_cleanly_without_compiler(tmp_path):
    (tmp_path / "sitecustomize.py").write_text(BLOCK_CYTHON, encoding="utf-8")
    env = dict(os.environ)
    env["YYZJ_NO_PAUSE"] = "1"
    env["YYZJ_VCVARS"] = str(tmp_path / "missing-vcvars64.bat")
    env["PYTHONPATH"] = str(tmp_path) + os.pathsep + env.get("PYTHONPATH", "")
    env["PATH"] = os.pathsep.join(
        p for p in env.get("PATH", "").split(os.pathsep) if p and "MSVC" not in p
    )
    result = subprocess.run(
        r"tools\build-license-pyd.bat", shell=True, cwd=ROOT, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    assert "构建环境不可用" in result.stdout, result.stdout + result.stderr
