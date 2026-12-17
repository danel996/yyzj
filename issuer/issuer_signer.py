# -*- coding: utf-8 -*-
"""独立授权程序（纯授权）：内置私钥，输入机器码，输出序列号。

打包后的 `yyzj-issuer.exe` 只保留授权能力：双击运行后粘贴现场机器码，
屏幕输出序列号，并在 exe 同目录写入 `serial.txt`；不提供 keygen/import/clean 子命令，
也不需要命令行参数。序列号格式与现场 `yyzj.license` 验证端一致：
    YYZJ- + base64url( b"Y1" + 机器码(32B) + 授权秒数(4B, big-endian) + RSA-PSS-SHA256 签名(256B) )
"""
from __future__ import annotations

import base64
import sys
import time
from pathlib import Path

_MACHINE_PREFIX = "YYZJ-MC-"
_SERIAL_PREFIX = "YYZJ-"


class SerialError(Exception):
    """机器码格式错误。"""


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
    """用内嵌私钥签名并拼装序列号（格式同 yyzj.license.encode_serial）。"""
    from cryptography.hazmat.primitives import serialization

    machine_bytes = _parse_machine_code(machine)
    issued = int(time.time())
    body = b"Y1" + machine_bytes + issued.to_bytes(4, "big")
    private_key = serialization.load_pem_private_key(private_pem, password=None)
    signature = private_key.sign(body, *_pss())
    token = body + signature
    return _SERIAL_PREFIX + base64.urlsafe_b64encode(token).decode("ascii").rstrip("=")


def _exe_dir() -> Path:
    if "__compiled__" in globals():
        return Path(sys.argv[0]).resolve().parent
    return Path(__file__).resolve().parent


def run(private_pem: bytes, *, out_dir: Path | None = None) -> int:
    """交互式授权：从标准输入读取机器码，输出序列号并写入 serial.txt。"""
    print("yyzj 授权程序")
    print("请粘贴现场机器码（YYZJ-MC-...）后回车。")
    while True:
        try:
            machine = input("机器码：").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 2
        if not machine:
            print("× 未输入机器码")
            return 2
        try:
            serial = encode_serial(machine, private_pem)
        except SerialError as exc:
            print(f"× {exc}，请重新输入。")
            continue
        except Exception as exc:  # 内嵌私钥异常等
            print(f"× 授权失败：{exc}")
            return 2
        target = Path(out_dir) if out_dir is not None else _exe_dir()
        target_file = target / "serial.txt"
        try:
            target_file.write_text(serial, encoding="utf-8")
            print(f"√ 已生成授权序列号并保存：{target_file}")
        except OSError as exc:
            print(f"× 序列号已生成，但写入 {target_file} 失败：{exc}")
        print(f"序列号：{serial}")
        try:
            input("按回车键退出...")
        except (EOFError, KeyboardInterrupt):
            print()
        return 0


def main() -> int:
    from _embedded_key import PRIVATE_PEM

    return run(PRIVATE_PEM)


if __name__ == "__main__":
    raise SystemExit(main())
