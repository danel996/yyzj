# -*- coding: utf-8 -*-
"""把 yyzj + recognizers + algorithms 编成单个 Nuitka pyd。

第三方库（tensorflow/torch/numpy 等）用 --nofollow-imports 排除，运行时从 .pixi 加载。
公钥在临时源码副本里注入 license.py，再编进 pyd。产物在 build/nuitka-yyzj/。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "build" / "nuitka-yyzj"
PACKAGES = ("yyzj", "recognizers", "algorithms")
PLACEHOLDER = 'PUBLIC_KEY_PEM = ""'


def inject_public_key(source: Path, pem_path: Path) -> None:
    """把公钥注入授权模块源码的 PUBLIC_KEY_PEM 占位符。"""
    if not pem_path.is_file():
        raise RuntimeError(f"缺少 {pem_path}，请先运行 issuer\\license-tool.bat keygen")
    text = source.read_text(encoding="utf-8")
    if PLACEHOLDER not in text:
        raise RuntimeError("license.py 中没有 PUBLIC_KEY_PEM 占位，无法注入")
    source.write_text(
        text.replace(PLACEHOLDER, "PUBLIC_KEY_PEM = " + repr(pem_path.read_text()), 1),
        encoding="utf-8",
    )


def main() -> int:
    try:
        import nuitka  # noqa: F401
    except ImportError:
        print("× 未安装 nuitka，请先 pip install nuitka")
        return 2
    pem = ROOT / "issuer" / "public.pem"
    if not pem.is_file():
        print(f"× 缺少 {pem}，请先运行 issuer\\license-tool.bat keygen")
        return 2

    work = Path(tempfile.mkdtemp(prefix="yyzj-nuitka-src-"))
    try:
        for name in PACKAGES:
            shutil.copytree(
                ROOT / name, work / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyd"),
            )
        inject_public_key(work / "yyzj" / "license.py", pem)

        OUT.mkdir(parents=True, exist_ok=True)
        # clcache/Nuitka 缓存会按路径命中旧产物，源码改了也可能复用；强制全量重建。
        shutil.rmtree(OUT / "yyzj.build", ignore_errors=True)
        for old in OUT.glob("yyzj*.pyd"):
            old.unlink()
        cmd = [
            sys.executable, "-m", "nuitka", "--module", "--nofollow-imports",
            "--disable-cache=all", "--remove-output",
            *[f"--include-package={name}" for name in PACKAGES],
            f"--output-dir={OUT}", "yyzj",
        ]
        env = {**os.environ, "PYTHONPATH": str(work)}
        result = subprocess.run(cmd, cwd=work, env=env)
        if result.returncode != 0:
            return result.returncode

        pyd = OUT / "yyzj.cp310-win_amd64.pyd"
        if not pyd.is_file():
            print("× Nuitka 未生成 yyzj.cp310-win_amd64.pyd")
            return 2

        code = (
            "import yyzj.license as l; p=open(%r,encoding='utf-8').read(); "
            "print('pem_match:', l.PUBLIC_KEY_PEM == p)"
        ) % str(pem)
        verify = subprocess.run(
            [sys.executable, "-c", code], cwd=OUT,
            env={**os.environ, "PYTHONPATH": str(OUT)},
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if verify.returncode != 0 or "pem_match: True" not in verify.stdout:
            print(f"× 编译产物验证失败：{verify.stdout}{verify.stderr}")
            return 2

        print(f"√ 已生成 {pyd}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
