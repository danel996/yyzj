# -*- coding: utf-8 -*-
"""交付包启动前的授权模块完整性校验。"""
import hashlib
import json
from pathlib import Path

import pytest

import run
from yyzj import integrity

ROOT = Path(__file__).resolve().parent.parent
# 完整性校验只看 SHA256，与 pyd 内容无关；用合成样本，避免依赖真实构建产物。
PYD_NAME = "yyzj.cp310-win_amd64.pyd"
PYD_BYTES = b"fake nuitka pyd payload for hash check"


def _write_pyd(dest: Path) -> Path:
    dest.write_bytes(PYD_BYTES)
    return dest


def _pkg(tmp_path) -> Path:
    """模拟 pyd 内 __file__ 的父目录（包根/yyzj）；包根是 tmp_path。"""
    pkg = tmp_path / "yyzj"
    pkg.mkdir(exist_ok=True)
    return pkg


def _write_manifest(root: Path) -> None:
    """清单写在包根，键是相对包根的 pyd 文件名。"""
    manifest = {}
    for pyd in root.glob("*.pyd"):
        manifest[pyd.name] = hashlib.sha256(pyd.read_bytes()).hexdigest()
    (root / integrity.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")


def test_source_mode_skips_check(tmp_path):
    pkg = _pkg(tmp_path)
    (pkg / "license.py").write_text("PUBLIC_KEY_PEM = ''\n", encoding="utf-8")
    issuer = tmp_path / "issuer"
    issuer.mkdir()
    (issuer / "public.pem").write_text("dummy", encoding="utf-8")
    assert integrity.check_license_module(pkg) is None


def test_license_py_fallback_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    (pkg / "license.py").write_text("PUBLIC_KEY_PEM = ''\n", encoding="utf-8")
    with pytest.raises(integrity.IntegrityError, match="回退"):
        integrity.check_license_module(pkg)


def test_missing_module_rejected(tmp_path):
    with pytest.raises(integrity.IntegrityError, match="缺失"):
        integrity.check_license_module(_pkg(tmp_path))


def test_real_pyd_passes(tmp_path):
    pkg = _pkg(tmp_path)
    _write_pyd(tmp_path / PYD_NAME)
    _write_manifest(tmp_path)
    assert integrity.check_license_module(pkg) is None


def test_nuitka_single_pyd_at_root_passes(tmp_path):
    """新布局：pyd 与清单同级于包根。"""
    pyd = _write_pyd(tmp_path / PYD_NAME)
    pkg = _pkg(tmp_path)
    (tmp_path / integrity.MANIFEST).write_text(
        json.dumps({pyd.name: hashlib.sha256(pyd.read_bytes()).hexdigest()}),
        encoding="utf-8",
    )
    assert integrity.check_license_module(pkg) is None


def test_missing_manifest_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    _write_pyd(tmp_path / PYD_NAME)
    with pytest.raises(integrity.IntegrityError, match="缺少 integrity_manifest.json"):
        integrity.check_license_module(pkg)


def test_tampered_pyd_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    dest = _write_pyd(tmp_path / PYD_NAME)
    _write_manifest(tmp_path)
    data = bytearray(dest.read_bytes())
    data[0] ^= 0xFF
    dest.write_bytes(data)
    with pytest.raises(integrity.IntegrityError, match="完整性"):
        integrity.check_license_module(pkg)


def test_multiple_pyds_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    _write_pyd(tmp_path / "license.cp310-win_amd64.pyd")
    _write_pyd(tmp_path / "license.other.pyd")
    _write_manifest(tmp_path)
    with pytest.raises(integrity.IntegrityError, match="异常"):
        integrity.check_license_module(pkg)


def test_run_entry_refuses_tampered_module(monkeypatch):
    def boom(*args, **kwargs):
        raise integrity.IntegrityError("模块被替换")

    monkeypatch.setattr(integrity, "check_license_module", boom)
    monkeypatch.setitem(run.HANDLERS, "serve", lambda argv: 0)
    assert run.main(["serve"]) == 2


def test_create_app_checks_integrity(monkeypatch):
    from yyzj.server import app as app_mod

    def boom():
        raise integrity.IntegrityError("模块被替换")

    monkeypatch.setattr(app_mod.integrity, "check_license_module", boom)
    with pytest.raises(integrity.IntegrityError, match="模块被替换"):
        app_mod.create_app(None)


def test_create_app_rejects_license_py_fallback(tmp_path, monkeypatch):
    from yyzj.server import app as app_mod

    pkg = _pkg(tmp_path)
    (pkg / "license.py").write_text("PUBLIC_KEY_PEM = ''\n", encoding="utf-8")
    monkeypatch.setattr(integrity, "__file__", str(pkg / "integrity.py"))
    with pytest.raises(integrity.IntegrityError, match="回退"):
        app_mod.create_app(None)


def test_create_app_checks_serial_license(tmp_path, monkeypatch):
    """下沉到 create_app 的序列号闸门：非空公钥 + 无授权文件时拒绝启动。

    固定查找 config/license.lic；源码模式（空公钥）由其他测试覆盖自动放行。
    """
    from yyzj import license
    from yyzj.server import app as app_mod

    real_pem = "-----BEGIN PUBLIC KEY-----\nTEST\n-----END PUBLIC KEY-----"
    monkeypatch.setattr(license, "PUBLIC_KEY_PEM", real_pem)
    monkeypatch.chdir(tmp_path)  # config/license.lic 落在这个临时目录下，确保不存在

    with pytest.raises(license.LicenseError, match="未授权"):
        app_mod.create_app(None)


def test_create_app_checks_fixed_license_path(tmp_path, monkeypatch):
    """闸门以固定参数调用：argv 为空、config_db 为空 → 落到 config/license.lic。"""
    from yyzj import license
    from yyzj.server import app as app_mod

    class GateReached(Exception):
        pass

    seen = {}
    def fake_check(argv, config_db):
        seen["argv"] = argv
        seen["config_db"] = config_db
        raise GateReached

    monkeypatch.setattr(license, "check_license", fake_check)
    with pytest.raises(GateReached):
        app_mod.create_app(None)
    assert seen == {"argv": [], "config_db": None}
