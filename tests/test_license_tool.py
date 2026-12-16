# -*- coding: utf-8 -*-
"""授权管理方侧序列号生成器。"""
from pathlib import Path


def test_keygen_and_issue(tmp_path):
    from tools import license_tool

    license_tool.keygen(tmp_path / "private.pem", tmp_path / "public.pem")
    assert (tmp_path / "private.pem").exists() and (tmp_path / "public.pem").exists()
    machine = "YYZJ-MC-" + "-".join(["AAAA"] * 13)
    out = tmp_path / "serial.txt"
    license_tool.issue(machine, (tmp_path / "private.pem").read_bytes(), out)
    assert out.read_text().startswith("YYZJ-")
