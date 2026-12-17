# -*- coding: utf-8 -*-
"""一键构建脚本的步骤顺序与失败中止测试。"""
import zipfile
from pathlib import Path

import scripts.build_packages as bp


def _fake_zip(tmp_path, mode):
    p = tmp_path / f"{mode}-yyzj-test.zip"
    entry = "yyzj-issuer.exe" if mode == "issuer" else "yyzj.cp310-win_amd64.pyd"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr(entry, "x")
    return p


def test_build_all_runs_steps_in_order(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bp, "_check_keys", lambda: 0)
    monkeypatch.setattr(bp, "_build_pyd", lambda: calls.append("pyd") or 0)
    monkeypatch.setattr(bp, "_verify_gate", lambda: calls.append("gate") or 0)
    monkeypatch.setattr(
        bp.build_machine_code_exe, "build",
        lambda force=False: calls.append(("machine-code-exe", force)) or 0,
    )
    monkeypatch.setattr(
        bp.build_issuer_exe, "build",
        lambda force=False: calls.append(("exe", force)) or 0,
    )

    def fake_build(mode):
        calls.append(("package", mode))
        return _fake_zip(tmp_path, mode)

    monkeypatch.setattr(bp.package, "build", fake_build)

    assert bp.build_all(force_exe=True) == 0
    assert calls == [
        "pyd", "gate", ("machine-code-exe", True), ("exe", True),
        ("package", "deploy"), ("package", "issuer"),
    ]


def test_build_all_stops_when_pyd_fails(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bp, "_check_keys", lambda: 0)
    monkeypatch.setattr(bp, "_build_pyd", lambda: 2)
    monkeypatch.setattr(bp, "_verify_gate", lambda: calls.append("gate") or 0)
    monkeypatch.setattr(bp.package, "build", lambda mode: calls.append(mode))

    assert bp.build_all() == 2
    assert calls == []


def test_reuse_exe_flag_passes_force_false(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bp, "_check_keys", lambda: 0)
    monkeypatch.setattr(bp, "_build_pyd", lambda: 0)
    monkeypatch.setattr(bp, "_verify_gate", lambda: 0)
    monkeypatch.setattr(
        bp.build_machine_code_exe, "build",
        lambda force=False: calls.append(("machine", force)) or 0,
    )
    monkeypatch.setattr(
        bp.build_issuer_exe, "build",
        lambda force=False: calls.append(("issuer", force)) or 0,
    )
    monkeypatch.setattr(bp.package, "build", lambda mode: _fake_zip(tmp_path, mode))

    assert bp.main(["--reuse-exe"]) == 0
    assert calls == [("machine", False), ("issuer", False)]


def test_build_all_stops_when_machine_code_exe_fails(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bp, "_check_keys", lambda: 0)
    monkeypatch.setattr(bp, "_build_pyd", lambda: 0)
    monkeypatch.setattr(bp, "_verify_gate", lambda: 0)
    monkeypatch.setattr(bp.build_machine_code_exe, "build", lambda force=False: 2)
    monkeypatch.setattr(
        bp.build_issuer_exe, "build",
        lambda force=False: calls.append("issuer") or 0,
    )
    monkeypatch.setattr(bp.package, "build", lambda mode: calls.append(mode))

    assert bp.build_all() == 2
    assert calls == []


def test_build_all_stops_when_keys_missing(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(bp, "_check_keys", lambda: 2)
    monkeypatch.setattr(bp, "_build_pyd", lambda: calls.append("pyd") or 0)
    monkeypatch.setattr(bp.package, "build", lambda mode: calls.append(mode))

    assert bp.build_all() == 2
    assert calls == []
