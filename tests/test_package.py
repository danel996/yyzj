"""打包脚本：根目录 .pixi 与子目录 .pixi 一律排除，现场自行 pixi install。"""
import scripts.package as package
from scripts.package import ROOT, _ignore_factory


def test_output_filename_starts_with_mode_prefix():
    for mode in ("deploy", "maintainer"):
        out = package.build(mode, dry_run=True)
        assert out.name.startswith(f"{mode}-yyzj-")
        assert out.name.endswith(".zip")


def test_deploy_compiles_sources_and_rewrites_bats(tmp_path):
    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    src = stage / "yyzj" / "demo.py"
    src.write_text("VALUE = 1\n", encoding="utf-8")
    bat = stage / "check.bat"
    bat.write_text('"%PY%" scripts\\launch.py run.py check\r\n', encoding="utf-8")

    package.compile_sources_to_pyc(stage)
    package.rewrite_bat_entries(stage)

    assert not src.exists()
    assert (stage / "yyzj" / "demo.pyc").exists()
    assert "scripts\\launch.pyc run.pyc" in bat.read_text(encoding="utf-8")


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
        if mode == "deploy":
            assert "README.md" in ignored
        else:
            assert "README.md" not in ignored


def test_deploy_excludes_root_docs_but_maintainer_keeps():
    root = str(ROOT)
    assert "docs" in _ignore_factory("deploy")(root, ["docs", "README.md"])
    assert "docs" not in _ignore_factory("maintainer")(root, ["docs", "README.md"])


def test_deploy_excludes_tests_meta_and_unrelated_scripts():
    root = str(ROOT)
    deploy = _ignore_factory("deploy")
    assert "tests" in deploy(root, ["tests", "README.md"])

    web_ignored = deploy(str(ROOT / "web"),
                         ["dist", "src", "index.html", "package.json", "vite.config.ts"])
    assert "dist" not in web_ignored
    assert {"src", "index.html", "package.json", "vite.config.ts"} <= web_ignored

    meta = ["TODO.md", "CLAUDE.md", "changelog.md", "AGENTS.md", "AGENTS.local.md"]
    assert set(meta) <= deploy(root, meta)

    scripts = str(ROOT / "scripts")
    ignored = deploy(scripts, ["accept_40180.py", "split_40086.py", "launch.py", "package.py"])
    assert {"accept_40180.py", "split_40086.py"} <= ignored
    assert "launch.py" not in ignored
    assert "package.py" not in ignored

    maint = _ignore_factory("maintainer")
    assert "tests" not in maint(root, ["tests"])


def test_maintainer_bundles_private_key_but_not_serials():
    """维护者包带 tools/（签发工具、公钥、私钥、预编译 pyd），但不带已签发的序列号。"""
    root = str(ROOT)
    ignore = _ignore_factory("maintainer")
    assert "tools" not in ignore(root, ["tools", "README.md"])

    tools = str(ROOT / "tools")
    in_tools = ignore(tools, ["license_tool.py", "public.pem", "license.cp310-win_amd64.pyd",
                              "private.pem", "serial.txt"])
    assert "license_tool.py" not in in_tools
    assert "public.pem" not in in_tools
    assert "license.cp310-win_amd64.pyd" not in in_tools
    assert "private.pem" not in in_tools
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
    """工作流目录与技能锁文件不随包发布；deploy 另排除根 README、.git*、node_modules。"""
    root = str(ROOT)
    common = [".claude", ".agents", ".comet", ".superpowers", "openspec", "skills-lock.json"]
    for mode in ("deploy", "maintainer"):
        ignored = _ignore_factory(mode)(root, common)
        assert set(common) <= ignored, mode

    extra = ["README.md", ".gitattributes", ".gitignore", ".git", "node_modules"]
    assert set(extra) <= _ignore_factory("deploy")(root, extra)
    assert "node_modules" in _ignore_factory("deploy")(str(ROOT / "web"), ["node_modules"])
    assert "README.md" not in _ignore_factory("maintainer")(root, ["README.md"])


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
