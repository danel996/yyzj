# -*- coding: utf-8 -*-
"""授权人员侧独立授权程序（issuer/）：不依赖业务代码与 pyd。"""
import base64
from pathlib import Path


def _machine_code(raw: bytes = bytes(range(32))) -> str:
    encoded = base64.b32encode(raw).decode("ascii").rstrip("=")
    return "YYZJ-MC-" + "-".join(encoded[i:i + 4] for i in range(0, len(encoded), 4))


def test_keygen_and_issue(tmp_path):
    from issuer import license_tool

    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    assert (tmp_path / "private.pem").exists() and (tmp_path / "public.pem").exists()
    machine = "YYZJ-MC-" + "-".join(["AAAA"] * 13)
    out = tmp_path / "serial.txt"
    license_tool.issue(machine, (tmp_path / "private.pem").read_bytes(), out)
    assert out.read_text().startswith("YYZJ-")


def test_issued_serial_verifies_with_runtime_license(tmp_path):
    """独立授权程序产出的序列号必须能被现场 yyzj.license 验签通过。"""
    from issuer import license_tool
    from yyzj import license as runtime

    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    machine = _machine_code()
    serial = license_tool.issue(
        machine, (tmp_path / "private.pem").read_bytes(),
    )
    payload = runtime.parse_serial(serial, (tmp_path / "public.pem").read_bytes())
    assert payload["machine"] == bytes(range(32)).hex()


def test_issuer_has_no_business_import():
    """issuer 版授权程序不得导入 yyzj（独立程序不依赖业务代码）。"""
    import re

    root = Path(__file__).resolve().parent.parent / "issuer"
    for name in ("license_tool.py", "issuer_signer.py"):
        text = (root / name).read_text(encoding="utf-8")
        assert not re.search(r"^\s*(?:from|import)\s+yyzj\b", text, re.MULTILINE)


def test_pure_signer_interactive_issue(tmp_path, monkeypatch):
    """纯授权程序：输入机器码 -> 输出序列号并写 serial.txt，格式可被现场验签。"""
    from issuer import issuer_signer, license_tool
    from yyzj import license as runtime

    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    machine = _machine_code()
    answers = iter([machine, ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers, ""))
    rc = issuer_signer.run(
        (tmp_path / "private.pem").read_bytes(), out_dir=tmp_path,
    )
    assert rc == 0
    serial = (tmp_path / "serial.txt").read_text(encoding="utf-8")
    payload = runtime.parse_serial(serial, (tmp_path / "public.pem").read_bytes())
    assert payload["machine"] == bytes(range(32)).hex()


def test_pure_signer_retries_bad_machine_code(tmp_path, monkeypatch):
    """机器码格式错误时提示重输；输入 EOF 退出。"""
    from issuer import issuer_signer, license_tool

    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    answers = iter(["YYZJ-BAD", EOFError])
    def fake_input(prompt=""):
        value = next(answers)
        if value is EOFError:
            raise EOFError
        return value

    monkeypatch.setattr("builtins.input", fake_input)
    rc = issuer_signer.run((tmp_path / "private.pem").read_bytes(), out_dir=tmp_path)
    assert rc == 2
    assert not (tmp_path / "serial.txt").exists()
