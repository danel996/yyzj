# -*- coding: utf-8 -*-
"""用 Nuitka 把纯授权程序打成独立 exe：build/issuer-exe/yyzj-issuer.exe。

exe 只做一件事：内置 issuer/private.pem 私钥（编译时注入，不落盘到交付目录），
运行后输入现场机器码，输出序列号并写 serial.txt。不包含 keygen/import/clean
子命令，也不需要命令行参数；目标机器无需 Python/pixi/cryptography。

编译前会核对 issuer/private.pem 与 issuer/public.pem 成对，避免把不匹配的私钥编进 exe。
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
SRC_DIR = ROOT / "issuer"
SIGNER = SRC_DIR / "issuer_signer.py"
PRIVATE_KEY = SRC_DIR / "private.pem"
PUBLIC_KEY = SRC_DIR / "public.pem"
OUT_DIR = ROOT / "build" / "issuer-exe"
EXE = OUT_DIR / "yyzj-issuer.exe"


def _check_pair() -> int:
    """核对 private.pem 与 public.pem 成对；不匹配拒绝编译。"""
    if not PRIVATE_KEY.is_file():
        print(f"× 缺少私钥 {PRIVATE_KEY}，请先在开发机执行 issuer\\license-tool.bat keygen")
        return 2
    if not PUBLIC_KEY.is_file():
        print(f"× 缺少公钥 {PUBLIC_KEY}")
        return 2
    if importlib.util.find_spec("cryptography") is None:
        print("× 缺少 cryptography，无法核对密钥对")
        return 2
    from cryptography.hazmat.primitives import serialization

    try:
        private_key = serialization.load_pem_private_key(PRIVATE_KEY.read_bytes(), password=None)
        public_key = serialization.load_pem_public_key(PUBLIC_KEY.read_bytes())
    except (ValueError, TypeError) as exc:
        print(f"× 私钥/公钥文件无效：{exc}")
        return 2
    private_der = private_key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    public_der = public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    if private_der != public_der:
        print("× 私钥与 public.pem 不成对，拒绝编译授权 exe（请先统一密钥对并重编 pyd）")
        return 2
    return 0


def _is_stale() -> bool:
    if not EXE.is_file():
        return True
    sources = [SIGNER, PRIVATE_KEY, PUBLIC_KEY]
    return EXE.stat().st_mtime < max(p.stat().st_mtime for p in sources if p.is_file())


def build(force: bool = False) -> int:
    if not SIGNER.is_file():
        print(f"× 缺少授权程序源码 {SIGNER}")
        return 2
    if not force and not _is_stale():
        print(f"· 授权程序 exe 已是最新：{EXE}")
        return 0
    if _check_pair() != 0:
        return 2
    if importlib.util.find_spec("nuitka") is None:
        print("× 未安装 Nuitka；请在编译机执行 pip install nuitka==4.4.3 后重试")
        return 2

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if EXE.exists():
        EXE.unlink()

    stage = Path(tempfile.mkdtemp(prefix="yyzj-issuer-build-"))
    try:
        shutil.copy2(SIGNER, stage / "issuer_signer.py")
        private_pem = PRIVATE_KEY.read_bytes()
        (stage / "_embedded_key.py").write_text(
            "PRIVATE_PEM = " + repr(private_pem) + "\n", encoding="utf-8",
        )
        entry = stage / "entry.py"
        entry.write_text(
            "# -*- coding: utf-8 -*-\n"
            "import issuer_signer\n"
            "from _embedded_key import PRIVATE_PEM\n"
            "raise SystemExit(issuer_signer.run(PRIVATE_PEM))\n",
            encoding="utf-8",
        )
        cmd = [
            sys.executable, "-m", "nuitka",
            "--onefile",
            "--assume-yes-for-downloads",
            f"--output-dir={OUT_DIR}",
            "--output-filename=yyzj-issuer.exe",
            "--remove-output",
            "--nofollow-import-to=pytest",
            "--nofollow-import-to=unittest",
            str(entry),
        ]
        env = {**os.environ}
        paths = [str(stage)]
        if env.get("PYTHONPATH"):
            paths.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(paths)
        print("Building signer exe with Nuitka (embedded private key)...")
        result = subprocess.run(cmd, cwd=str(ROOT), env=env)
        if result.returncode != 0:
            print(f"× Nuitka 编译失败（exit {result.returncode}）")
            return result.returncode or 1
    finally:
        shutil.rmtree(stage, ignore_errors=True)

    if not EXE.is_file():
        print(f"× 编译完成但未找到 {EXE}")
        return 1
    print(f"√ 已生成 {EXE}（{EXE.stat().st_size} bytes，内嵌私钥，纯授权程序）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build standalone signer exe with Nuitka")
    parser.add_argument("--force", action="store_true", help="rebuild even if exe is up to date")
    args = parser.parse_args(argv)
    return build(force=args.force)


if __name__ == "__main__":
    raise SystemExit(main())
