# -*- coding: utf-8 -*-
"""授权模块：机器码、序列号编解码、离线激活。"""
import re

import pytest


def test_machine_code_shape_and_stability(monkeypatch):
    import yyzj.license as lic

    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    code = lic.machine_code()
    assert code.startswith("YYZJ-MC-")
    assert re.fullmatch(r"YYZJ-MC-(?:[A-Z2-7]{4})(?:-[A-Z2-7]{4}){12}", code)
    assert code == lic.machine_code()


@pytest.fixture
def rsa_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    pub = key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return pub, priv


def test_serial_roundtrip_and_tamper(monkeypatch, rsa_keys):
    import yyzj.license as lic

    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    pub, priv = rsa_keys
    serial = lic.encode_serial(lic.machine_code(), priv)
    payload = lic.parse_serial(serial, pub)
    assert payload["machine"] == lic.fingerprint()
    bad = serial[:-2] + ("AA" if serial[-2:] != "AA" else "BB")
    with pytest.raises(lic.LicenseError, match="签名无效"):
        lic.parse_serial(bad, pub)


def test_machine_mismatch_reason(monkeypatch, rsa_keys, tmp_path):
    import yyzj.license as lic

    pub, priv = rsa_keys
    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", pub.decode())
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(range(32)))
    serial = lic.encode_serial(lic.machine_code(), priv)
    monkeypatch.setattr(lic, "_machine_bytes", lambda: bytes(reversed(range(32))))
    with pytest.raises(lic.LicenseError, match="机器码不符"):
        lic.activate(serial, ["--license", str(tmp_path / "license.lic")], None)


def test_missing_and_broken_license_file(monkeypatch, tmp_path):
    import yyzj.license as lic

    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", "not-empty")
    with pytest.raises(lic.LicenseError, match="未授权"):
        lic.check_license(["--license", str(tmp_path / "none.lic")], None)


def test_dev_mode_is_noop(monkeypatch):
    import yyzj.license as lic

    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", "")
    assert lic.check_license([], None) is None
    assert "未启用" in lic.license_status([], None)


def test_corrupt_license_file_reports_unauthorized(monkeypatch, tmp_path):
    import yyzj.license as lic

    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", "not-empty")
    path = tmp_path / "license.lic"
    path.write_text("garbage", encoding="utf-8")
    with pytest.raises(lic.LicenseError, match="未授权"):
        lic.check_license(["--license", str(path)], None)
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(lic.LicenseError, match="未授权"):
        lic.check_license(["--license", str(path)], None)
