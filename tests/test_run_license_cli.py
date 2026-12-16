# -*- coding: utf-8 -*-
"""run.py 授权命令与入口校验。"""


def test_allowed_commands_without_license(tmp_path):
    import run

    assert run.cmd_machine_code([]) == 0
    rc = run.cmd_activate(["--license", str(tmp_path / "none.lic"), "YYZJ-BROKEN"])
    assert rc == 2
    assert run.cmd_check(["--config-db", str(tmp_path / "yyzj.db")]) in (0, 1)


def test_entry_gate_blocks_business_command(tmp_path, monkeypatch):
    import run
    import yyzj.license as lic

    monkeypatch.setattr(lic, "PUBLIC_KEY_PEM", "not-empty")
    monkeypatch.setattr(run, "check_python", lambda: True)
    monkeypatch.setattr(run.os, "chdir", lambda *a: None)
    called = []
    monkeypatch.setitem(run.HANDLERS, "serve", lambda argv: called.append(1) or 0)
    rc = run.main(["serve", "--license", str(tmp_path / "none.lic")])
    assert rc == 2
    assert called == []
