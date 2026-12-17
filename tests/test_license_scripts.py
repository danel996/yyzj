# -*- coding: utf-8 -*-
"""授权流程的 bat 封装：文档里的操作都通过这些脚本完成。"""
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _run(script: str, *args) -> subprocess.CompletedProcess:
    cmd = " ".join([script, *args])
    env = {**os.environ, "YYZJ_NO_PAUSE": "1"}  # 测试里跳过 pause，避免无控制台时卡住
    return subprocess.run(
        cmd, shell=True, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60,
    )


def test_activate_bat_reports_bad_serial():
    result = _run("activate.bat", "YYZJ-BROKEN")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "序列号格式错误" in result.stdout


def test_activate_bat_accepts_license_path(tmp_path):
    result = _run("activate.bat", "YYZJ-BROKEN", str(tmp_path / "custom.lic"))
    assert result.returncode == 2
    assert "序列号格式错误" in result.stdout


def test_license_tool_bat_issues_serial(tmp_path):
    out = tmp_path / "serial.txt"
    result = _run(
        r"issuer\license-tool.bat", "issue",
        "--machine", "YYZJ-MC-" + "-".join(["AAAA"] * 13),
        "--out", str(out),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert out.read_text(encoding="utf-8").startswith("YYZJ-")


def test_license_tool_bat_usage_without_args():
    result = _run(r"issuer\license-tool.bat")
    assert result.returncode == 2
    assert "license-tool.bat" in result.stdout
    assert "keygen.bat" in result.stdout


def test_license_tool_bat_keygen_subcommand_removed():
    result = _run(r"issuer\license-tool.bat", "keygen")
    assert result.returncode == 2
    assert "keygen.bat" in result.stdout


def test_keygen_bat_generates_pair_without_args(tmp_path):
    issuer = tmp_path / "issuer"
    issuer.mkdir()
    shutil.copy(ROOT / "issuer" / "keygen.bat", issuer / "keygen.bat")
    shutil.copy(ROOT / "issuer" / "license_tool.py", issuer / "license_tool.py")
    env = {**os.environ, "YYZJ_NO_PAUSE": "1"}
    env["PATH"] = str(ROOT / ".pixi" / "envs" / "default") + os.pathsep + env.get("PATH", "")
    result = subprocess.run(
        r"issuer\keygen.bat", shell=True, cwd=tmp_path, env=env,
        stdin=subprocess.DEVNULL, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "private.pem" in result.stdout
    assert (issuer / "private.pem").is_file()
    assert (issuer / "public.pem").is_file()
