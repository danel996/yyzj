# -*- coding: utf-8 -*-
"""授权人员侧：私钥导入与清理（独立授权程序自带）。

private.pem 是机密文件，必须妥善保管、不得泄露或转发。授权完成后是否清理工作副本由持有人决定：
clean 是可选操作（零写覆盖并删除），不强制；只要私钥留在本目录，需要时可直接继续授权。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent


def _load_private(pem: bytes):
    from cryptography.hazmat.primitives import serialization

    try:
        return serialization.load_pem_private_key(pem, password=None)
    except (ValueError, TypeError) as exc:
        raise RuntimeError("私钥不是有效的 PEM 私钥（或使用了不支持的口令）") from exc


def _public_der(key) -> bytes:
    from cryptography.hazmat.primitives import serialization

    if hasattr(key, "public_key"):
        key = key.public_key()
    return key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
    )


def import_key(source: str) -> int:
    """把离线介质里的 private.pem 导入本目录，并核对与公钥成对。"""
    src = Path(source).expanduser()
    if not src.is_file():
        raise RuntimeError(f"未找到离线私钥文件：{src}")

    dest = BASE / "private.pem"
    if dest.exists():
        raise RuntimeError("private.pem 已存在；如需替换请先运行 private-key.bat clean")

    public_pem = BASE / "public.pem"
    if not public_pem.is_file():
        raise RuntimeError(f"缺少 {public_pem}，无法核对公钥；请从打包者取得成对公钥")

    from cryptography.hazmat.primitives import serialization

    pem = src.read_bytes()
    key = _load_private(pem)
    try:
        shipped = serialization.load_pem_public_key(public_pem.read_bytes())
    except (ValueError, TypeError) as exc:
        raise RuntimeError("public.pem 损坏，无法核对") from exc
    if _public_der(key) != _public_der(shipped):
        raise RuntimeError("私钥与当前 public.pem 不成对；授权的序列号现场会报「签名无效」")

    shutil.copyfile(src, dest)
    try:
        dest.chmod(stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass
    fingerprint = hashlib.sha256(public_pem.read_bytes()).hexdigest()
    print(f"√ 已导入 {dest}（public.pem SHA256: {fingerprint}）")
    print("  private.pem 是机密文件，请妥善保管、不要泄露或转发；不需要时可运行 private-key.bat clean")
    return 0


def clean_key() -> int:
    """可选：零写覆盖并删除本目录 private.pem（不强制，由持有人按保管要求决定）。"""
    path = BASE / "private.pem"
    if not path.exists():
        print("· private.pem 不存在，无需清理")
        return 0
    size = path.stat().st_size
    try:
        path.chmod(stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass
    with open(path, "r+b", buffering=0) as fh:
        fh.write(b"\0" * size)
        fh.flush()
        os.fsync(fh.fileno())
    path.unlink()
    print("√ private.pem 已零写并删除；离线介质请妥善保管")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="授权人员侧私钥导入与清理（清理为可选项）")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_import = sub.add_parser("import", help="从离线介质导入私钥")
    p_import.add_argument("source", help="离线介质中 private.pem 的路径")
    sub.add_parser("clean", help="零写并删除 private.pem")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "import":
            return import_key(args.source)
        return clean_key()
    except RuntimeError as exc:
        print(f"× {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
