# -*- coding: utf-8 -*-
"""一键构建全部产物：编译 pyd -> 校验闸门 -> 编译机器码 exe/授权 exe -> 打两个包。

用法：
    python scripts/build_packages.py [--reuse-exe]

默认强制重编 Nuitka pyd 和三个 exe（授权 exe 内嵌当前 issuer/private.pem）；
--reuse-exe 在 exe 已是最新时跳过重编，节省时间。

步骤：
    1. tools/build-yYZJ_nuitka.bat      编译 build/nuitka-yyzj/yyzj.cp310-win_amd64.pyd
    2. tools/verify_deploy_gate.py      确认 pyd 内的授权闸门生效
    3. tools/build_machine_code_exe.py  编译 build/machine-code-exe/yyzj-machine-code.exe
    4. tools/build_tray_exe.py          编译 build/tray-exe/yyzj-tray.exe（无控制台托盘）
    5. tools/build_issuer_exe.py        编译 build/issuer-exe/yyzj-issuer.exe（内嵌私钥）
    6. scripts/package.py deploy        打 packages/deploy-yyzj-*.zip
    7. scripts/package.py issuer        打 packages/issuer-yyzj-*.zip

输出：两个 zip 的路径、大小、SHA256 与内容摘要。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import package
from tools import build_issuer_exe, build_machine_code_exe, build_tray_exe


def _section(title: str) -> None:
    print("\n" + "=" * 60)
    print(title)
    print("=" * 60, flush=True)


def _run(cmd: list[str], extra_env: dict[str, str] | None = None) -> int:
    env = {**os.environ}
    env.update(extra_env or {})
    print("$ " + " ".join(str(c) for c in cmd), flush=True)
    result = subprocess.run(cmd, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL)
    return result.returncode


def _check_keys() -> int:
    _section("0/7 检查授权密钥")
    return build_issuer_exe._check_pair()


def _build_pyd() -> int:
    _section("1/7 编译 Nuitka 单 pyd")
    script = ROOT / "tools" / "build_yYZJ_nuitka.py"
    if not script.is_file():
        print(f"× 缺少 {script}")
        return 2
    # 直接调用 Nuitka（与授权 exe 编译一致，由 Nuitka 自行探测 MSVC）；
    # 不走 tools\build-yyzj-nuitka.bat 的 vcvars，避免其覆盖 SDK 探测环境。
    rc = _run([sys.executable, str(script)])
    if rc != 0:
        print(f"× pyd 编译失败（exit {rc}）")
    return rc


def _verify_gate() -> int:
    _section("2/7 校验 deploy 授权闸门")
    script = ROOT / "tools" / "verify_deploy_gate.py"
    if not script.is_file():
        print(f"× 缺少 {script}")
        return 2
    rc = _run([sys.executable, str(script)])
    if rc != 0:
        print(f"× 授权闸门校验失败（exit {rc}）")
    return rc


def _print_summary(label: str, out: Path, *, show_entries: bool) -> None:
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    with zipfile.ZipFile(out) as zf:
        names = sorted(n for n in zf.namelist() if not n.endswith("/"))
    size = out.stat().st_size
    print(f"√ {label}")
    print(f"  文件:   {out}")
    print(f"  大小:   {size} bytes ({size / 1024 / 1024:.2f} MB)")
    print(f"  SHA256: {digest}")
    if show_entries:
        print(f"  内容:   {', '.join(names)}")
    else:
        print(f"  文件数: {len(names)}")


def build_all(force_exe: bool = True) -> int:
    rc = _check_keys()
    if rc != 0:
        return rc
    rc = _build_pyd()
    if rc != 0:
        return rc
    rc = _verify_gate()
    if rc != 0:
        return rc

    _section("3/7 编译机器码 exe")
    rc = build_machine_code_exe.build(force=force_exe)
    if rc != 0:
        print(f"× 机器码 exe 编译失败（exit {rc}）")
        return rc

    _section("4/7 编译托盘启动器 exe")
    rc = build_tray_exe.build(force=force_exe)
    if rc != 0:
        print(f"× 托盘启动器 exe 编译失败（exit {rc}）")
        return rc

    _section("5/7 编译授权 exe")
    rc = build_issuer_exe.build(force=force_exe)
    if rc != 0:
        print(f"× 授权 exe 编译失败（exit {rc}）")
        return rc

    _section("6/7 打现场交付包（deploy）")
    deploy_out = package.build("deploy")
    if not deploy_out.is_file():
        print(f"× 未找到交付包 {deploy_out}")
        return 1

    _section("7/7 打独立授权包（issuer）")
    issuer_out = package.build("issuer")
    if not issuer_out.is_file():
        print(f"× 未找到授权包 {issuer_out}")
        return 1

    _section("构建完成")
    _print_summary("现场交付包", deploy_out, show_entries=False)
    _print_summary("独立授权包", issuer_out, show_entries=True)
    print("  提醒：授权 exe 已内嵌私钥，按密件保管、不得泄露或转发")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一键编译 pyd、机器码 exe、授权 exe 并打包 deploy/issuer")
    parser.add_argument("--reuse-exe", action="store_true",
                        help="机器码、托盘、授权三个 exe 已是最新时跳过重编（默认强制重编）")
    args = parser.parse_args(argv)
    return build_all(force_exe=not args.reuse_exe)


if __name__ == "__main__":
    raise SystemExit(main())
