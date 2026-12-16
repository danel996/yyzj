# -*- coding: utf-8 -*-
"""签发者侧私钥临时导入/清理：导入需核对公钥成对，用完必须从工作机删除。"""
import hashlib
import os
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tools import private_key_tool as pkt

ROOT = Path(__file__).resolve().parent.parent


def _keypair(tmp_path, key_size=1024):
    key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    private = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    tools = tmp_path / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    (tools / "public.pem").write_bytes(public)
    src = tmp_path / "offline" / "private.pem"
    src.parent.mkdir(exist_ok=True)
    src.write_bytes(private)
    return src


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    src = _keypair(tmp_path)
    monkeypatch.setattr(pkt, "ROOT", tmp_path)
    return src


def test_import_then_clean(sandbox, tmp_path, capsys):
    dest = tmp_path / "tools" / "private.pem"
    assert pkt.import_key(str(sandbox)) == 0
    assert dest.read_bytes() == sandbox.read_bytes()
    expected = hashlib.sha256((tmp_path / "tools" / "public.pem").read_bytes()).hexdigest()
    assert expected in capsys.readouterr().out

    assert pkt.clean_key() == 0
    assert not dest.exists()


def test_import_rejects_unpaired_key(sandbox, tmp_path):
    other = _keypair(tmp_path / "other")
    with pytest.raises(RuntimeError, match="不成对"):
        pkt.import_key(str(other))
    assert not (tmp_path / "tools" / "private.pem").exists()


def test_import_refuses_when_key_already_present(sandbox, tmp_path):
    pkt.import_key(str(sandbox))
    with pytest.raises(RuntimeError, match="已存在"):
        pkt.import_key(str(sandbox))


def test_import_reports_missing_source(sandbox):
    with pytest.raises(RuntimeError, match="未找到离线私钥文件"):
        pkt.import_key(str(sandbox.parent / "missing.pem"))


def test_clean_is_noop_without_key(sandbox):
    assert pkt.clean_key() == 0


def test_private_key_bat_usage_without_args():
    env = {**os.environ, "YYZJ_NO_PAUSE": "1"}
    result = subprocess.run(
        r"tools\private-key.bat", shell=True, cwd=ROOT, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert result.returncode == 2
    assert "private-key.bat" in result.stdout
