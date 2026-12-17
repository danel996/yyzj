# -*- coding: utf-8 -*-
"""独立授权程序：生成 RSA 密钥对、按现场机器码生成授权序列号。

自包含：不导入 yyzj 业务包、不依赖 .pyd，只依赖 cryptography。
序列号格式与现场验证模块 yyzj.license 保持一致：
    YYZJ- + base64url( b"Y1" + 机器码(32B) + 授权秒数(4B, big-endian) + RSA-PSS-SHA256 签名(256B) )
"""
from __future__ import annotations

import argparse
import base64
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
DEFAULT_PRIVATE = BASE / "private.pem"
DEFAULT_PUBLIC = BASE / "public.pem"
KEY_SIZE = 2048

_MACHINE_PREFIX = "YYZJ-MC-"
_SERIAL_PREFIX = "YYZJ-"


class SerialError(Exception):
    """机器码/序列号格式错误。"""


def _parse_machine_code(code: str) -> bytes:
    text = str(code or "").strip()
    if not text.startswith(_MACHINE_PREFIX):
        raise SerialError("机器码格式错误")
    encoded = text[len(_MACHINE_PREFIX):].replace("-", "")
    try:
        raw = base64.b32decode(encoded + "=" * (-len(encoded) % 8))
    except Exception as exc:
        raise SerialError("机器码格式错误") from exc
    if len(raw) != 32:
        raise SerialError("机器码格式错误")
    return raw


def _pss():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    return padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256()


def encode_serial(machine: str, private_pem: bytes) -> str:
    """签名并拼装序列号（格式同 yyzj.license.encode_serial）。"""
    from cryptography.hazmat.primitives import serialization

    machine_bytes = _parse_machine_code(machine)
    issued = int(time.time())
    body = b"Y1" + machine_bytes + issued.to_bytes(4, "big")
    private_key = serialization.load_pem_private_key(private_pem, password=None)
    signature = private_key.sign(body, *_pss())
    token = body + signature
    return _SERIAL_PREFIX + base64.urlsafe_b64encode(token).decode("ascii").rstrip("=")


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
    """生成授权序列号；给出 out 时同时写文件，返回序列号字符串。"""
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
    p_issue = sub.add_parser("issue", help="按机器码生成授权序列号")
    p_issue.add_argument("--machine", required=True)
    p_issue.add_argument("--out", default=str(DEFAULT_PRIVATE.parent / "serial.txt"),
                         help="输出文件（默认程序目录下 serial.txt）")
    args = parser.parse_args(argv)
    try:
        if args.cmd == "keygen":
            keygen(DEFAULT_PRIVATE, DEFAULT_PUBLIC)
            print(f"√ 已生成 {DEFAULT_PRIVATE} / {DEFAULT_PUBLIC}")
            return 0
        if not DEFAULT_PRIVATE.is_file():
            raise SerialError(
                f"缺少私钥 {DEFAULT_PRIVATE}；请先用 private-key.bat import 导入离线私钥，"
                "或首次用 license-tool.bat keygen 生成密钥对"
            )
        issue(args.machine, DEFAULT_PRIVATE.read_bytes(), args.out)
        print(f"√ 已生成授权序列号：{args.out}")
        return 0
    except SerialError as exc:
        print(f"× {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
