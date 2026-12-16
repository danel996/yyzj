"""打包脚本：根目录 .pixi 与子目录 .pixi 一律排除，现场自行 pixi install。"""
import scripts.package as package
from scripts.package import ROOT, _ignore_factory


def test_output_filename_starts_with_mode_prefix():
    for mode in ("deploy", "maintainer"):
        out = package.build(mode, dry_run=True)
        assert out.name.startswith(f"{mode}-yyzj-")
        assert out.name.endswith(".zip")


def test_nested_pixi_excluded_in_all_modes():
    nested = str(ROOT / "algorithms" / "lightgbm")
    for mode in ("deploy", "maintainer"):
        ignored = _ignore_factory(mode)(nested, [".pixi", "main.py"])
        assert ".pixi" in ignored
        assert "main.py" not in ignored


def test_root_pixi_excluded_in_all_modes():
    root = str(ROOT)
    for mode in ("deploy", "maintainer"):
        ignored = _ignore_factory(mode)(root, [".pixi", "README.md"])
        assert ".pixi" in ignored
        assert "README.md" not in ignored


def test_maintainer_keeps_tools_but_never_private_key():
    """维护者包带 tools/（签发工具、公钥、预编译 pyd），但私钥与序列号不进包。"""
    root = str(ROOT)
    ignore = _ignore_factory("maintainer")
    assert "tools" not in ignore(root, ["tools", "README.md"])

    tools = str(ROOT / "tools")
    in_tools = ignore(tools, ["license_tool.py", "public.pem", "license.cp310-win_amd64.pyd",
                              "private.pem", "serial.txt"])
    assert "license_tool.py" not in in_tools
    assert "public.pem" not in in_tools
    assert "license.cp310-win_amd64.pyd" not in in_tools
    assert "private.pem" in in_tools
    assert "serial.txt" in in_tools

    assert "tools" in _ignore_factory("deploy")(root, ["tools", "README.md"])


def test_builtin_recognizer_model_is_packaged():
    """内置识别模型随包发布；算法包的排除规则只作用于自己的目录。"""
    builtin = str(ROOT / "recognizers" / "40108-20261108")
    for mode in ("deploy", "maintainer"):
        ignored = _ignore_factory(mode)(builtin, ["model.joblib", "meta.json", "README.md"])
        assert "model.joblib" not in ignored
        assert "meta.json" not in ignored
        assert "README.md" not in ignored


def test_workflow_artifacts_not_packaged():
    """Claude/Agent/Comet/OpenSpec 工作流目录与技能锁文件不随包发布。"""
    root = str(ROOT)
    names = [".claude", ".agents", ".comet", "openspec", "skills-lock.json", "README.md"]
    for mode in ("deploy", "maintainer"):
        ignored = _ignore_factory(mode)(root, names)
        for name in names[:-1]:
            assert name in ignored, (mode, name)
        assert "README.md" not in ignored


def test_algorithm_package_excludes_are_declared_in_registry():
    pb_models = str(ROOT / "algorithms" / "pb_hgb" / "models")
    ignored = _ignore_factory("deploy")(pb_models, ["hgb.joblib", "params_5min.json"])
    assert "hgb.joblib" in ignored
    assert "params_5min.json" not in ignored

    pinn_cache = str(ROOT / "algorithms" / "pinn" / "artifacts" / "cache")
    ignored = _ignore_factory("deploy")(pinn_cache, ["preproc_x.npz", "keep.pt"])
    assert "preproc_x.npz" in ignored
    assert "keep.pt" not in ignored


def test_build_web_runs_npm_and_checks_dist(tmp_path, monkeypatch):
    """打包前的 npm build 必须执行，且 dist 缺失时中止。"""
    dist = tmp_path / "web" / "dist"
    dist.mkdir(parents=True)
    (dist / "index.html").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(package, "ROOT", tmp_path)
    monkeypatch.setattr(package.shutil, "which", lambda name: "npm" if name in ("npm.cmd", "npm") else None)
    calls = []
    monkeypatch.setattr(package.subprocess, "run", lambda cmd, cwd, check: calls.append((cmd, cwd, check)))
    package._build_web()
    assert calls == [(["npm", "run", "build"], tmp_path / "web", True)]

    (dist / "index.html").unlink()
    try:
        package._build_web()
    except RuntimeError as exc:
        assert "web/dist/index.html" in str(exc)
    else:
        raise AssertionError("dist 缺失时应中止")
