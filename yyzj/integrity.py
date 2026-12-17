# -*- coding: utf-8 -*-
"""校验预编译授权模块完整性。

dev/开发人员源码目录没有编译产物（只有明文 license.py），跳过校验；
deploy 在包根带单个 Nuitka .pyd 和打包时生成的 integrity_manifest.json（同级），启动前按清单核对 SHA256。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

MANIFEST = "integrity_manifest.json"


class IntegrityError(RuntimeError):
    """授权模块缺失、重复或哈希不符。"""


def check_license_module(package_dir: Path | None = None) -> None:
    base = Path(package_dir) if package_dir is not None else Path(__file__).resolve().parent
    root = base.parent
    # 清单与 pyd 都在包根（root）：deploy 没有 yyzj/ 目录，__file__ 是 pyd 内的虚拟路径。
    manifest_path = root / MANIFEST
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise IntegrityError(f"授权模块完整性校验失败：{MANIFEST} 损坏") from exc
        pyd_entries = sorted(rel for rel in manifest if str(rel).endswith(".pyd"))
        if pyd_entries:
            license_entries = [rel for rel in pyd_entries if Path(rel).name.startswith("license")]
            if len(license_entries) > 1:
                raise IntegrityError(f"授权模块异常：发现 {len(license_entries)} 个 license*.pyd")
            for rel in pyd_entries:
                path = (root / rel).resolve()
                try:
                    path.relative_to(root)
                except ValueError as exc:
                    raise IntegrityError(f"授权模块完整性校验失败：{rel} 越界") from exc
                if not path.is_file():
                    raise IntegrityError(f"授权模块完整性校验失败：{rel} 缺失")
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                if digest != manifest[rel]:
                    raise IntegrityError(f"授权模块完整性校验失败：{rel}")
            return
        raise IntegrityError(f"授权模块完整性校验失败：{MANIFEST} 未登记 .pyd")

    # 无清单：源码模式或篡改回退
    if list(root.glob("yyzj*.pyd")):
        raise IntegrityError(f"授权模块完整性校验失败：缺少 {MANIFEST}")
    source = base / "license.py"
    # 源码模式有 issuer\public.pem；交付包没有。pyd 被删、源码被塞回 = 篡改回退。
    if source.exists() and not (root / "issuer" / "public.pem").is_file():
        raise IntegrityError("授权模块缺失：检测到 license.py 回退，拒绝启动")
    if not source.exists():
        raise IntegrityError("授权模块缺失：既无 .pyd 也无 license.py")
    return  # 源码模式：明文 license.py + issuer\public.pem，授权未启用
