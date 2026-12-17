# -*- coding: utf-8 -*-
"""用 Nuitka 把机器码程序打成独立 exe：build/machine-code-exe/yyzj-machine-code.exe。

exe 只做一件事：读取当前机器的磁盘卷序列号与 MAC，按 yyzj.license.machine_code()
输出 YYZJ-MC-... 并等待回车退出。目标机器无需 Python/pixi，也不依赖 deploy 的 .pyd。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "machine_code.py"
LICENSE_PY = ROOT / "yyzj" / "license.py"
PACKAGE_INIT = ROOT / "yyzj" / "__init__.py"
OUT_DIR = ROOT / "build" / "machine-code-exe"
EXE = OUT_DIR / "yyzj-machine-code.exe"

ENTRY = """# -*- coding: utf-8 -*-
from yyzj.license import machine_code

print(machine_code())
try:
    input("按回车键退出...")
except (EOFError, KeyboardInterrupt):
    print()
"""


def _is_stale() -> bool:
    if not EXE.is_file():
        return True
    sources = [SCRIPT, LICENSE_PY, PACKAGE_INIT]
    return EXE.stat().st_mtime < max(p.stat().st_mtime for p in sources if p.is_file())


def build(force: bool = False) -> int:
    if not SCRIPT.is_file():
        print(f"× 缺少机器码程序源码 {SCRIPT}")
        return 2
    if not force and not _is_stale():
        print(f"· 机器码 exe 已是最新：{EXE}")
        return 0
    if importlib.util.find_spec("nuitka") is None:
        print("× 未安装 Nuitka；请在项目根执行 pixi install 后重试")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if EXE.exists():
        EXE.unlink()

    stage = Path(tempfile.mkdtemp(prefix="yyzj-machine-code-build-"))
    try:
        entry = stage / "entry.py"
        entry.write_text(ENTRY, encoding="utf-8")
        cmd = [
            sys.executable, "-m", "nuitka",
            "--onefile",
            "--assume-yes-for-downloads",
            f"--output-dir={OUT_DIR}",
            "--output-filename=yyzj-machine-code.exe",
            "--remove-output",
            "--nofollow-import-to=pytest",
            "--nofollow-import-to=unittest",
            "--nofollow-import-to=cryptography",
            str(entry),
        ]
        env = {**os.environ}
        paths = [str(stage), str(ROOT)]
        if env.get("PYTHONPATH"):
            paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(paths)
        print("Building machine code exe with Nuitka...")
        result = subprocess.run(cmd, cwd=str(ROOT), env=env)
        if result.returncode != 0:
            print(f"× Nuitka 编译失败（exit {result.returncode}）")
            return result.returncode or 1
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    if not EXE.is_file():
        print(f"× 编译完成但未找到 {EXE}")
        return 1
    print(f"√ 已生成 {EXE}（{EXE.stat().st_size} bytes，独立机器码程序）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone machine code exe with Nuitka")
    parser.add_argument("--force", action="store_true", help="rebuild even if exe is up to date")
    args = parser.parse_args(argv)
    return build(force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
