# -*- coding: utf-8 -*-
"""授权管理方侧授权工具：生成 RSA 密钥对，按现场机器码签发序列号。

本工具不随交付包发布；私钥 tools/private.pem 仅在授权管理方侧保管。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yyzj.license import encode_serial

KEY_SIZE = 2048
DEFAULT_PRIVATE = Path(__file__).resolve().parent / "private.pem"
DEFAULT_PUBLIC = Path(__file__).resolve().parent / "public.pem"


def keygen(private_path, public_path) -> None:
    """生成 RSA-2048 密钥对，PEM 落盘。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=KEY_SIZE)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    private_path = Path(private_path)
    private_path.parent.mkdir(parents=True, exist_ok=True)
    private_path.write_bytes(private_pem)
    public_path = Path(public_path)
    public_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_bytes(public_pem)


def issue(machine: str, private_pem: bytes, out=None) -> str:
    """签发序列号；给出 out 时同时写文件，返回序列号字符串。"""
    serial = encode_serial(machine, private_pem)
    if out:
        out = Path(out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(serial, encoding="utf-8")
    return serial


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="yyzj 序列号生成器")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen", help="生成密钥对")
    p_issue = sub.add_parser("issue", help="按机器码签发序列号")
    p_issue.add_argument("--machine", required=True)
    p_issue.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    if args.cmd == "keygen":
        keygen(DEFAULT_PRIVATE, DEFAULT_PUBLIC)
        print(f"√ 已生成 {DEFAULT_PRIVATE} / {DEFAULT_PUBLIC}")
        return 0
    issue(args.machine, DEFAULT_PRIVATE.read_bytes(), args.out)
    print(f"√ 已签发：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
