# -*- coding: utf-8 -*-
"""deploy/dev 打包时授权模块的保护差异。"""
import shutil
import subprocess
import sys

import pytest


def test_deploy_staging(tmp_path, monkeypatch):
    import scripts.package as pkg

    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    (stage / "yyzj" / "license.py").write_text("PUBLIC_KEY_PEM = ''\n")
    sp = stage / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
    sp.mkdir(parents=True)
    monkeypatch.setattr(
        pkg, "_install_license_pyd",
        lambda s: (s / "yyzj" / "license.cp310-win_amd64.pyd").write_text("stub"),
    )
    pkg.protect_authorization(stage, mode="deploy")
    assert (stage / "yyzj" / "license.py").exists() is False
    assert list((stage / "yyzj").glob("license*.pyd"))
    assert (sp / "sitecustomize.py").exists()


def test_deploy_protection_needs_no_compiler(tmp_path, monkeypatch):
    """普通打包只复制预编译 .pyd；Cython/MSVC 不可用时仍可完成保护阶段。"""
    import sys
    from pathlib import Path

    import scripts.package as pkg
    from tools import build_license_pyd as builder

    monkeypatch.setitem(sys.modules, "Cython", None)
    monkeypatch.setitem(sys.modules, "Cython.Build", None)
    monkeypatch.setattr(builder, "VCVARS", Path("C:/does-not-exist/vcvars64.bat"))
    monkeypatch.setenv("PATH", "")

    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    (stage / "yyzj" / "license.py").write_text("PUBLIC_KEY_PEM = ''\n")
    sp = stage / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
    sp.mkdir(parents=True)

    pkg.protect_authorization(stage, mode="deploy")
    assert not (stage / "yyzj" / "license.py").exists()
    assert next(iter((stage / "yyzj").glob("license*.pyd"))).stat().st_size > 0
    assert (sp / "sitecustomize.py").exists()


def test_ignore_only_excludes_root_tools_dir():
    """根 tools/（私钥与厂商脚本）不打包；site-packages 里的 tools/ 必须保留。"""
    import scripts.package as pkg

    ignore = pkg._ignore_factory("deploy")
    assert "tools" in ignore(str(pkg.ROOT), ["tools", "var", "config"])

    pandas_core = (pkg.ROOT / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
                   / "pandas" / "core")
    assert "tools" not in ignore(str(pandas_core), ["tools", "__pycache__"])


def test_install_license_pyd_accepts_other_python_tag(tmp_path, monkeypatch):
    """打包按 license*.pyd 取产物，不绑死 cp310。"""
    import scripts.package as pkg

    monkeypatch.setattr(pkg, "ROOT", tmp_path)
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "license.cp311-win_amd64.pyd").write_bytes(b"pyd")
    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)

    pkg._install_license_pyd(stage)
    assert (stage / "yyzj" / "license.cp311-win_amd64.pyd").read_bytes() == b"pyd"


def test_vcvars_version_is_overridable(monkeypatch, tmp_path):
    """YYZJ_VCVARS_VER 可覆盖写死的 14.29 工具集版本。"""
    from types import SimpleNamespace

    from tools import build_license_pyd as builder

    vcvars = tmp_path / "vcvars64.bat"
    vcvars.write_text("", encoding="utf-8")
    captured = []

    def fake_run(cmd, **kwargs):
        captured.append(cmd)
        return SimpleNamespace(stdout="")

    monkeypatch.setattr(builder, "VCVARS", vcvars)
    monkeypatch.setattr(builder.shutil, "which", lambda _: None)
    monkeypatch.setattr(builder.subprocess, "run", fake_run)
    monkeypatch.setenv("YYZJ_VCVARS_VER", "14.44")

    builder.ensure_msvc()
    assert "-vcvars_ver=14.44" in captured[0]


def test_dev_staging_unchanged(tmp_path):
    import scripts.package as pkg

    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    src = stage / "yyzj" / "license.py"
    src.write_text("PUBLIC_KEY_PEM = ''\n")
    sp = stage / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
    sp.mkdir(parents=True)
    pkg.protect_authorization(stage, mode="dev")
    assert src.exists()
    assert not (sp / "sitecustomize.py").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="预编译产物仅 Windows")
def test_prebuilt_pyd_carries_public_key(tmp_path):
    """分发的 .pyd 必须自带公钥，普通开发者无需 Cython/MSVC 也能验证。"""
    from tools import build_license_pyd as builder

    pyds = sorted((builder.ROOT / "tools").glob("license*.pyd"))
    assert pyds, "缺少预编译产物，需由维护者用 --save 生成并提交"
    pyd = pyds[0]
    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    shutil.copy(pyd, stage / "yyzj" / pyd.name)
    code = ("import yyzj.license as l; "
            "from cryptography.hazmat.primitives import serialization as s; "
            "s.load_pem_public_key(l.PUBLIC_KEY_PEM.encode()); "
            "print(len(l.PUBLIC_KEY_PEM))")
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=stage,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0
    assert int(result.stdout.strip()) > 100, result.stderr
