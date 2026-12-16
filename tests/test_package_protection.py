# -*- coding: utf-8 -*-
"""deploy/dev 打包时授权模块的保护差异。"""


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
