# -*- coding: utf-8 -*-
"""离线授权：机器码、序列号编解码、激活与校验。

模块顶层只用标准库；cryptography 在授权/验签函数内部延迟导入，
以便 run.py 的 check 命令在依赖损坏时仍可运行。
"""
from __future__ import annotations

import base64
import ctypes
import hashlib
import sys
import time
import uuid
from pathlib import Path

# 构建时由 Nuitka 脚本（tools/build_yYZJ_nuitka.py::inject_public_key）注入；
# 空串表示 dev 未启用授权校验。
PUBLIC_KEY_PEM = ""


class LicenseError(Exception):
    """授权失败。消息即现场提示文案。"""


# 免授权闸门的命令，与 run.py main() 的放行名单保持一致
# （machine-code 已改为独立 yyzj-machine-code.exe，不再是 run.py 命令）。
_ALLOWED_COMMANDS = ("check", "activate", "web-build", "test")
_MACHINE_PREFIX = "YYZJ-MC-"
_SERIAL_PREFIX = "YYZJ-"


def _volume_serial() -> str:
    """返回系统盘卷序列号（大写 hex）；非 Windows 用固定值便于测试。"""
    if sys.platform != "win32":
        return "TESTVOL"
    buf_name = ctypes.create_unicode_buffer(256)
    buf_fs = ctypes.create_unicode_buffer(256)
    serial = ctypes.c_uint32()
    fn = ctypes.windll.kernel32.GetVolumeInformationW
    fn.argtypes = [
        ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
        ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p, ctypes.c_uint32,
    ]
    fn.restype = ctypes.c_int
    ok = fn("C:\\", buf_name, 256, ctypes.byref(serial), None, None, buf_fs, 256)
    return f"{serial.value:08X}" if ok else "TESTVOL"


def _mac() -> str:
    return f"{uuid.getnode():012X}"


def _machine_bytes() -> bytes:
    raw = f"{_volume_serial()}|{_mac()}".encode("ascii")
    return hashlib.sha256(raw).digest()


def fingerprint() -> str:
    """32 字节机器指纹的 hex。"""
    return _machine_bytes().hex()


def machine_code() -> str:
    """给授权人员授权序列号用的机器码。"""
    encoded = base64.b32encode(_machine_bytes()).decode("ascii").rstrip("=")
    groups = [encoded[i:i + 4] for i in range(0, len(encoded), 4)]
    return _MACHINE_PREFIX + "-".join(groups)


def _parse_machine_code(code: str) -> bytes:
    text = str(code or "").strip()
    if not text.startswith(_MACHINE_PREFIX):
        raise LicenseError("机器码格式错误")
    encoded = text[len(_MACHINE_PREFIX):].replace("-", "")
    try:
        raw = base64.b32decode(encoded + "=" * (-len(encoded) % 8))
    except Exception as exc:
        raise LicenseError("机器码格式错误") from exc
    if len(raw) != 32:
        raise LicenseError("机器码格式错误")
    return raw


def _pss():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    return padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256()


def encode_serial(machine: str, private_pem: bytes) -> str:
    """授权人员侧授权：序列号 = 前缀 + base64url(版本+机器码+时间+签名)。"""
    from cryptography.hazmat.primitives import serialization

    machine_bytes = _parse_machine_code(machine)
    issued = int(time.time())
    body = b"Y1" + machine_bytes + issued.to_bytes(4, "big")
    private_key = serialization.load_pem_private_key(private_pem, password=None)
    signature = private_key.sign(body, *_pss())
    token = body + signature
    return _SERIAL_PREFIX + base64.urlsafe_b64encode(token).decode("ascii").rstrip("=")


def parse_serial(serial: str, public_pem: bytes) -> dict:
    """现场侧验签，返回 {"machine": hex, "issued": int}。"""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization

    text = str(serial or "").strip()
    if not text.startswith(_SERIAL_PREFIX):
        raise LicenseError("序列号格式错误")
    encoded = text[len(_SERIAL_PREFIX):]
    try:
        token = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except Exception as exc:
        raise LicenseError("序列号格式错误") from exc
    if len(token) != 294 or token[:2] != b"Y1":
        raise LicenseError("序列号格式错误")
    body, signature = token[:38], token[38:]
    try:
        public_key = serialization.load_pem_public_key(public_pem)
    except (ValueError, TypeError) as exc:
        raise LicenseError("授权公钥损坏") from exc
    try:
        public_key.verify(signature, body, *_pss())
    except InvalidSignature as exc:
        raise LicenseError("签名无效") from exc
    return {"machine": token[2:34].hex(), "issued": int.from_bytes(token[34:38], "big")}


def _option(argv: list[str], name: str) -> str | None:
    argv = list(argv or [])
    if name in argv:
        i = argv.index(name)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def resolve_license_path(argv: list[str], config_db: str | None) -> str:
    """授权文件位置：--license 优先，其次配置库同目录，最后 config/license.lic。"""
    explicit = _option(argv, "--license")
    if explicit:
        return explicit
    db = config_db or _option(argv, "--config-db")
    if db:
        return str(Path(db).parent / "license.lic")
    return "config/license.lic"


def _read_serial(path: str) -> str:
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except UnicodeError as exc:
        raise LicenseError("未授权（授权文件损坏）") from exc
    except OSError as exc:
        raise LicenseError("未授权（未找到授权文件）") from exc
    if not text:
        raise LicenseError("未授权（授权文件为空）")
    return text


def _verify(serial: str) -> dict:
    pem = PUBLIC_KEY_PEM.encode("utf-8") if isinstance(PUBLIC_KEY_PEM, str) else PUBLIC_KEY_PEM
    payload = parse_serial(serial, pem)
    if payload["machine"] != fingerprint():
        raise LicenseError(f"机器码不符，当前机器码：{machine_code()}")
    return payload


def activate(serial: str, argv: list[str], config_db: str | None) -> None:
    """校验序列号并写入授权文件。无需已有授权即可执行。"""
    text = str(serial or "").strip()
    _verify(text)
    path = Path(resolve_license_path(argv, config_db))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def check_license(argv: list[str], config_db: str | None) -> None:
    """业务命令启动前校验；dev 未注入公钥时直接放行。"""
    if not PUBLIC_KEY_PEM:
        return
    try:
        _verify(_read_serial(resolve_license_path(argv, config_db)))
    except LicenseError as exc:
        if "机器码不符" in str(exc):
            raise
        raise LicenseError(f"未授权（授权文件损坏）：{exc}") from exc


def license_status(argv: list[str], config_db: str | None) -> str:
    """给 run.py check 用：返回"有效"或具体原因，不抛异常。"""
    if not PUBLIC_KEY_PEM:
        return "授权未启用（开发模式）"
    try:
        check_license(argv, config_db)
        return "有效"
    except LicenseError as exc:
        return str(exc)
