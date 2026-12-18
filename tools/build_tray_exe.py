# -*- coding: utf-8 -*-
"""用 Nuitka 把托盘启动器打成独立 exe：build/tray-exe/yyzj-tray.exe。

exe 无控制台窗口（--windows-console-mode=disable），双击即启动托盘；托盘逻辑
与 scripts/serve_tray.py 完全相同，实际 serve 仍由同目录 .pixi 的 python.exe
经 scripts/launch.py 拉起。因此 exe 不是完全脱离 pixi 的独立服务，只是免去
bat/pythonw 路径依赖。
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "serve_tray.py"
OUT_DIR = ROOT / "build" / "tray-exe"
EXE = OUT_DIR / "yyzj-tray.exe"


def _is_stale() -> bool:
    if not EXE.is_file():
        return True
    return EXE.stat().st_mtime < SCRIPT.stat().st_mtime


def build(force: bool = False) -> int:
    if not SCRIPT.is_file():
        print(f"× 缺少托盘启动器源码 {SCRIPT}")
        return 2
    if not force and not _is_stale():
        print(f"· 托盘 exe 已是最新：{EXE}")
        return 0
    if importlib.util.find_spec("nuitka") is None:
        print("× 未安装 Nuitka；请在项目根执行 pixi install 后重试")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if EXE.exists():
        EXE.unlink()

    cmd = [
        sys.executable, "-m", "nuitka",
        "--onefile",
        "--windows-console-mode=disable",
        "--assume-yes-for-downloads",
        f"--output-dir={OUT_DIR}",
        "--output-filename=yyzj-tray.exe",
        "--remove-output",
        "--nofollow-import-to=pytest",
        "--nofollow-import-to=unittest",
        str(SCRIPT),
    ]
    env = {**os.environ}
    paths = [str(ROOT)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    print("Building tray exe with Nuitka...")
    result = subprocess.run(cmd, cwd=str(ROOT), env=env)
    if result.returncode != 0:
        print(f"× Nuitka 编译失败（exit {result.returncode}）")
        return result.returncode or 1

    if not EXE.is_file():
        print(f"× 编译完成但未找到 {EXE}")
        return 1
    print(f"√ 已生成 {EXE}（{EXE.stat().st_size} bytes，无控制台托盘启动器）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build tray launcher exe with Nuitka")
    parser.add_argument("--force", action="store_true", help="rebuild even if exe is up to date")
    args = parser.parse_args(argv)
    return build(force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
