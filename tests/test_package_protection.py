# -*- coding: utf-8 -*-
"""构建期授权工具与打包排除规则的回归测试。

deploy 现走 build_yYZJ_nuitka.py 产出的单个 Nuitka pyd（自带公钥），
旧的 protect_authorization / tools/license*.pyd 复制流程已移除。
本文件保留公钥注入与 deploy/issuer 打包排除规则的覆盖。
"""
from pathlib import Path

import pytest


def test_deploy_ignore_only_excludes_root_tools_and_issuer():
    """根 tools/、issuer/（授权源码与私钥）不打包；site-packages 里的 tools/ 必须保留。"""
    import scripts.package as pkg

    ignored = pkg._deploy_ignore(str(pkg.ROOT), ["tools", "issuer", "var", "config"])
    assert "tools" in ignored
    assert "issuer" in ignored

    pandas_core = (pkg.ROOT / ".pixi" / "envs" / "default" / "Lib" / "site-packages"
                   / "pandas" / "core")
    assert "tools" not in pkg._deploy_ignore(str(pandas_core), ["tools", "__pycache__"])


def test_workbuddy_not_packaged():
    """.workbuddy 是本机工作流数据（含工作日志），deploy 包不带。"""
    import scripts.package as pkg

    assert ".workbuddy" in pkg._deploy_ignore(str(pkg.ROOT), [".workbuddy"])


def test_inject_public_key(tmp_path):
    """公钥注入：把 pem 内容写进 license.py 的占位符，保留其余内容。"""
    from tools.build_yYZJ_nuitka import PLACEHOLDER, inject_public_key

    pem_path = tmp_path / "public.pem"
    pem = "TEST-PEM-CONTENT"
    pem_path.write_text(pem, encoding="utf-8")

    src = tmp_path / "license.py"
    src.write_text("# header\n" + PLACEHOLDER + "\n# tail\n", encoding="utf-8")

    inject_public_key(src, pem_path)

    result = src.read_text(encoding="utf-8")
    assert "PUBLIC_KEY_PEM = " + repr(pem) in result
    assert "# header" in result and "# tail" in result


def test_inject_public_key_requires_placeholder(tmp_path):
    """license.py 没有占位符时拒绝注入，避免静默产出无公钥的 pyd。"""
    from tools.build_yYZJ_nuitka import inject_public_key

    pem_path = tmp_path / "public.pem"
    pem_path.write_text("pem", encoding="utf-8")
    src = tmp_path / "license.py"
    src.write_text("PUBLIC_KEY_PEM = 'already'\n", encoding="utf-8")

    with pytest.raises(RuntimeError, match="占位"):
        inject_public_key(src, pem_path)
