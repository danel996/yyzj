# -*- coding: utf-8 -*-
"""校验预编译授权模块完整性。

dev/维护者源码目录没有 `yyzj\\license*.pyd`（只有明文 license.py），跳过校验；
交付包带 pyd，启动前核对 SHA256，阻止替换/篡改编译产物。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

# tools\build-license-pyd.bat 重编 pyd 后必须同步更新这个值（dev/deploy 包都会带本模块）。
EXPECTED_PYD_SHA256 = "833b6600e687e645861819066fbb3dc26ae84268a0fb35b532efcbee351a16fd"


class IntegrityError(RuntimeError):
    """授权模块缺失、重复或哈希不符。"""


def check_license_module(package_dir: Path | None = None) -> None:
    base = Path(package_dir) if package_dir is not None else Path(__file__).resolve().parent
    pyds = sorted(base.glob("license*.pyd"))
    if not pyds:
        source = base / "license.py"
        # 源码/维护者包有 tools\public.pem；交付包没有。pyd 被删、源码被塞回 = 篡改回退。
        if source.exists() and not (base.parent / "tools" / "public.pem").is_file():
            raise IntegrityError("授权模块缺失：检测到 license.py 回退，拒绝启动")
        if not source.exists():
            raise IntegrityError("授权模块缺失：既无 license*.pyd 也无 license.py")
        return  # 源码模式：明文 license.py + tools\public.pem，授权未启用
    if len(pyds) != 1:
        raise IntegrityError(f"授权模块异常：发现 {len(pyds)} 个 license*.pyd")
    digest = hashlib.sha256(pyds[0].read_bytes()).hexdigest()
    if digest != EXPECTED_PYD_SHA256:
        raise IntegrityError(f"授权模块完整性校验失败：{pyds[0].name}")
