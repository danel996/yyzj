# -*- coding: utf-8 -*-
"""签发者侧：私钥临时导入与用后清理。

私钥不随任何包分发。签发前从离线介质导入到 tools/private.pem，
签发后立即用 clean 从工作机删除并零写覆盖。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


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
    """把离线介质里的 private.pem 临时导入 tools/，并核对与公钥成对。"""
    src = Path(source).expanduser()
    if not src.is_file():
        raise RuntimeError(f"未找到离线私钥文件：{src}")

    dest = ROOT / "tools" / "private.pem"
    if dest.exists():
        raise RuntimeError("tools\\private.pem 已存在；请先运行 private-key.bat clean")

    public_pem = ROOT / "tools" / "public.pem"
    if not public_pem.is_file():
        raise RuntimeError(f"缺少 {public_pem}，无法核对公钥；请从打包者取得成对公钥")

    from cryptography.hazmat.primitives import serialization

    pem = src.read_bytes()
    key = _load_private(pem)
    try:
        shipped = serialization.load_pem_public_key(public_pem.read_bytes())
    except (ValueError, TypeError) as exc:
        raise RuntimeError("tools\\public.pem 损坏，无法核对") from exc
    if _public_der(key) != _public_der(shipped):
        raise RuntimeError("私钥与当前 public.pem 不成对；签发的序列号现场会报「签名无效」")

    shutil.copyfile(src, dest)
    try:
        dest.chmod(stat.S_IREAD | stat.S_IWRITE)
    except OSError:
        pass
    fingerprint = hashlib.sha256(public_pem.read_bytes()).hexdigest()
    print(f"√ 已临时导入 tools\\private.pem（public.pem SHA256: {fingerprint}）")
    print("  签发完成后立即运行 tools\\private-key.bat clean")
    return 0


def clean_key() -> int:
    """零写覆盖并删除 tools/private.pem；私钥不得留在工作机。"""
    path = ROOT / "tools" / "private.pem"
    if not path.exists():
        print("· tools\\private.pem 不存在，无需清理")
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
    print("√ tools\\private.pem 已零写并删除；离线介质请妥善保管")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="签发者侧私钥临时导入与清理")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_import = sub.add_parser("import", help="从离线介质临时导入私钥")
    p_import.add_argument("source", help="离线介质中 private.pem 的路径")
    sub.add_parser("clean", help="零写并删除 tools/private.pem")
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
