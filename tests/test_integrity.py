# -*- coding: utf-8 -*-
"""交付包启动前的授权模块完整性校验。"""
import shutil
from pathlib import Path

import pytest

import run
from yyzj import integrity

ROOT = Path(__file__).resolve().parent.parent
PYD = ROOT / "tools" / "license.cp310-win_amd64.pyd"


def _pkg(tmp_path) -> Path:
    pkg = tmp_path / "yyzj"
    pkg.mkdir(exist_ok=True)
    return pkg


def test_source_mode_skips_check(tmp_path):
    pkg = _pkg(tmp_path)
    (pkg / "license.py").write_text("PUBLIC_KEY_PEM = ''\n", encoding="utf-8")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "public.pem").write_text("dummy", encoding="utf-8")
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
    shutil.copy(PYD, pkg / PYD.name)
    assert integrity.check_license_module(pkg) is None


def test_tampered_pyd_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    dest = pkg / PYD.name
    shutil.copy(PYD, dest)
    data = bytearray(dest.read_bytes())
    data[0] ^= 0xFF
    dest.write_bytes(data)
    with pytest.raises(integrity.IntegrityError, match="完整性"):
        integrity.check_license_module(pkg)


def test_multiple_pyds_rejected(tmp_path):
    pkg = _pkg(tmp_path)
    shutil.copy(PYD, pkg / PYD.name)
    (pkg / "license.other.pyd").write_bytes(b"stub")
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
