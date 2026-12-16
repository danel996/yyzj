# -*- coding: utf-8 -*-
"""把 yyzj/license.py 编成当前解释器 ABI 的原生扩展（如 license.cp310-win_amd64.pyd）。

构建期工具，不随交付包发布。必须在 MSVC v142 环境下运行；若 cl 不在 PATH，
脚本通过 vcvars64.bat -vcvars_ver=<版本> 把环境导入当前进程。
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VCVARS = Path(os.environ.get(
    "YYZJ_VCVARS",
    r"C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat",
))
PLACEHOLDER = 'PUBLIC_KEY_PEM = ""'


def ensure_msvc() -> None:
    """把 vcvars64.bat 的环境变量导入当前进程，使 setuptools 能找到 cl。"""
    if shutil.which("cl"):
        return
    if not VCVARS.is_file():
        raise RuntimeError(f"未找到 MSVC v142 环境：{VCVARS}")
    toolset = os.environ.get("YYZJ_VCVARS_VER", "14.29")
    if not re.fullmatch(r"\d+(?:\.\d+)*", toolset):
        raise RuntimeError(f"YYZJ_VCVARS_VER 格式错误：{toolset}")
    env = subprocess.run(
        f'call "{VCVARS}" -vcvars_ver={toolset} && set',
        shell=True, capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout
    for line in env.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            os.environ[key] = value


def inject_public_key(source: Path) -> None:
    """把 tools/public.pem 注入授权模块源码。"""
    pem_path = ROOT / "tools" / "public.pem"
    if not pem_path.is_file():
        raise RuntimeError(f"缺少 {pem_path}，请先运行 license_tool.py keygen")
    text = source.read_text(encoding="utf-8")
    if PLACEHOLDER not in text:
        raise RuntimeError("yyzj/license.py 中没有 PUBLIC_KEY_PEM 占位，无法注入")
    source.write_text(
        text.replace(PLACEHOLDER, "PUBLIC_KEY_PEM = " + repr(pem_path.read_text()), 1),
        encoding="utf-8",
    )


def compile_license(stage: Path) -> Path:
    """在临时目录 Cython 编译，产物拷到 stage/yyzj/，返回 .pyd 路径。"""
    ensure_msvc()
    from Cython.Build import cythonize
    from setuptools import Extension, setup

    work = Path(tempfile.mkdtemp(prefix="yyzj-license-build-"))
    original_cwd = Path.cwd()
    try:
        pkg_dir = work / "yyzj"
        pkg_dir.mkdir()
        shutil.copy(stage / "yyzj" / "license.py", pkg_dir / "license.py")
        (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
        out = work / "out"
        tmp = work / "tmp"
        os.chdir(work)  # cythonize 的输入路径相对 cwd；必须编译注入后的临时源码
        setup(
            name="yyzj_license",
            ext_modules=cythonize(
                [Extension("yyzj.license", ["yyzj/license.py"])],
                language_level=3,
                build_dir=str(tmp),
            ),
            script_args=["build_ext", "--build-lib", str(out), "--build-temp", str(tmp)],
        )
        built = list(out.glob("yyzj/license*.pyd"))
        if not built:
            raise RuntimeError("Cython 编译未生成 .pyd")
        dest = stage / "yyzj" / built[0].name
        shutil.copy(built[0], dest)
        return dest
    finally:
        os.chdir(original_cwd)
        shutil.rmtree(work, ignore_errors=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="编译授权模块为 .pyd")
    parser.add_argument("--save", action="store_true", help="产物存到 tools/，供其他开发者打包复用")
    parser.add_argument("--verify", action="store_true", help="产物存到 yyzj/，供 import 验证")
    args = parser.parse_args(argv)
    if args.save or args.verify:
        try:
            ensure_msvc()
            __import__("Cython.Build")
        except Exception as exc:
            print(f"× 构建环境不可用：{exc}")
            return 2
        dest_dir = ROOT / "tools" if args.save else ROOT / "yyzj"
        work = Path(tempfile.mkdtemp(prefix="yyzj-license-build-"))
        try:
            src = work / "license.py"
            shutil.copy(ROOT / "yyzj" / "license.py", src)
            inject_public_key(src)
            stage = work
            (stage / "yyzj").mkdir()
            shutil.copy(src, stage / "yyzj" / "license.py")
            pyd = compile_license(stage)
            dest = dest_dir / pyd.name
            shutil.copy(pyd, dest)
            print(dest)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return 0
    raise SystemExit("用 --save 生成分发产物，或用 --verify 做 import 验证")


if __name__ == "__main__":
    raise SystemExit(main())
