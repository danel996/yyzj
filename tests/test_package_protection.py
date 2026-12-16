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
    monkeypatch.setattr(pkg, "_inject_public_key", lambda *a, **k: None)
    monkeypatch.setattr(
        pkg, "_compile_license_pyd",
        lambda s: (s / "yyzj" / "license.cp310-win_amd64.pyd").write_text("stub"),
    )
    pkg.protect_authorization(stage, mode="deploy")
    assert (stage / "yyzj" / "license.py").exists() is False
    assert list((stage / "yyzj").glob("license*.pyd"))
    assert (sp / "sitecustomize.py").exists()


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


@pytest.mark.skipif(sys.platform != "win32", reason="MSVC 编译仅 Windows")
def test_compiled_module_carries_public_key(tmp_path):
    """Cython 必须编译注入后的源码，否则 .pyd 里公钥为空，授权校验永不生效。"""
    pytest.importorskip("Cython")
    from tools import build_license_pyd as builder

    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    shutil.copy(builder.ROOT / "yyzj" / "license.py", stage / "yyzj" / "license.py")
    builder.inject_public_key(stage / "yyzj" / "license.py")
    pyd = builder.compile_license(stage)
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
    assert pyd.is_file()
