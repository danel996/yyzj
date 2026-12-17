"""打包脚本：根目录 .pixi 与子目录 .pixi 一律排除，现场自行 pixi install。"""
import pytest

import scripts.package as package
from scripts.package import ROOT, _deploy_ignore


def test_output_filename_starts_with_mode_prefix():
    for mode in ("deploy", "issuer"):
        out = package.build(mode, dry_run=True)
        assert out.name.startswith(f"{mode}-yyzj-")
        assert out.name.endswith(".zip")


def test_install_nuitka_pyd_replaces_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "ROOT", tmp_path)
    built = tmp_path / "build" / "nuitka-yyzj"
    built.mkdir(parents=True)
    (built / "yyzj.cp310-win_amd64.pyd").write_bytes(b"single-pyd")

    stage = tmp_path / "stage"
    (stage / "yyzj" / "core").mkdir(parents=True)
    (stage / "yyzj" / "license.py").write_text("PUBLIC_KEY_PEM = ''\n", encoding="utf-8")
    (stage / "yyzj" / "core" / "bundle.pyc").write_bytes(b"stale")

    package.install_nuitka_pyd(stage)
    assert not (stage / "yyzj").exists(), "yyzj/ 目录应整体删除"
    assert (stage / "yyzj.cp310-win_amd64.pyd").read_bytes() == b"single-pyd"
    manifest = __import__("json").loads((stage / "integrity_manifest.json").read_text(encoding="utf-8"))
    assert set(manifest) == {"yyzj.cp310-win_amd64.pyd"}


def test_install_nuitka_pyd_requires_build(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "ROOT", tmp_path)
    stage = tmp_path / "stage"
    (stage / "yyzj").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="build-yyzj-nuitka.bat"):
        package.install_nuitka_pyd(stage)


def test_install_machine_code_exe_copies_to_root(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "ROOT", tmp_path)
    built = tmp_path / "build" / "machine-code-exe"
    built.mkdir(parents=True)
    (built / "yyzj-machine-code.exe").write_bytes(b"machine-code-exe")
    stage = tmp_path / "stage"
    stage.mkdir()

    package.install_machine_code_exe(stage)
    assert (stage / "yyzj-machine-code.exe").read_bytes() == b"machine-code-exe"


def test_install_machine_code_exe_requires_build(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "ROOT", tmp_path)
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(RuntimeError, match="build-machine-code-exe.bat"):
        package.install_machine_code_exe(stage)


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


def test_nested_pixi_excluded():
    nested = str(ROOT / "algorithms" / "lightgbm")
    ignored = _deploy_ignore(nested, [".pixi", "main.py"])
    assert ".pixi" in ignored
    assert "main.py" not in ignored


def test_root_pixi_and_meta_excluded():
    root = str(ROOT)
    ignored = _deploy_ignore(root, [".pixi", "README.md"])
    assert ".pixi" in ignored
    assert "README.md" in ignored


def test_deploy_keeps_only_two_field_docs():
    root = str(ROOT)
    assert "README.md" in _deploy_ignore(root, ["docs", "README.md"])
    assert "docs" not in _deploy_ignore(root, ["docs", "README.md"])
    docs = str(ROOT / "docs")
    ignored = _deploy_ignore(docs, ["现场人员.md", "现场与Mock运行.md",
                                    "开发维护人员.md", "README.md", "superpowers"])
    assert "现场人员.md" not in ignored
    assert "现场与Mock运行.md" not in ignored
    assert {"开发维护人员.md", "README.md", "superpowers"} <= ignored


def test_deploy_excludes_tests_meta_and_unrelated_scripts():
    root = str(ROOT)
    assert "tests" in _deploy_ignore(root, ["tests", "README.md"])

    web_ignored = _deploy_ignore(str(ROOT / "web"),
                                 ["dist", "src", "index.html", "package.json", "vite.config.ts"])
    assert "dist" not in web_ignored
    assert {"src", "index.html", "package.json", "vite.config.ts"} <= web_ignored

    meta = ["TODO.md", "CLAUDE.md", "changelog.md", "AGENTS.md", "AGENTS.local.md"]
    assert set(meta) <= _deploy_ignore(root, meta)

    scripts = str(ROOT / "scripts")
    ignored = _deploy_ignore(scripts, [
        "accept_40180.py", "split_40086.py", "package.py", "build_packages.py",
        "git_package.py", "launch.py", "machine_code.py",
    ])
    assert {"accept_40180.py", "split_40086.py", "package.py", "build_packages.py",
            "git_package.py", "machine_code.py"} <= ignored
    assert "launch.py" not in ignored


def test_issuer_package_contains_only_exe(tmp_path, monkeypatch):
    """issuer 模式只打纯授权 exe（私钥内嵌），不含 bat/脚本/密钥文件/业务代码/pyd。"""
    import scripts.package as package

    src = tmp_path / "issuer"
    src.mkdir()
    (src / "license-tool.bat").write_text("stub", encoding="utf-8")
    (src / "license_tool.py").write_text("stub", encoding="utf-8")
    (src / "private.pem").write_bytes(b"key")
    (src / "serial.txt").write_text("issued", encoding="utf-8")
    exe_dir = tmp_path / "build" / "issuer-exe"
    exe_dir.mkdir(parents=True)
    (exe_dir / "yyzj-issuer.exe").write_bytes(b"exe")
    (tmp_path / "yyzj").mkdir()
    (tmp_path / "yyzj" / "app.py").write_text("business", encoding="utf-8")
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "yyzj.cp310-win_amd64.pyd").write_bytes(b"pyd")

    monkeypatch.setattr(package, "ROOT", tmp_path)
    monkeypatch.setattr(package, "ALWAYS_EXCLUDE", set())
    out = package.build("issuer")
    import zipfile

    with zipfile.ZipFile(out) as zf:
        names = sorted(n for n in zf.namelist() if not n.endswith("/"))
    assert names == ["yyzj-issuer.exe"]


def test_issuer_package_requires_exe(tmp_path, monkeypatch):
    """缺少编译好的授权 exe 时拒绝打半成品包，提示先编译。"""
    import pytest
    import scripts.package as package

    src = tmp_path / "issuer"
    src.mkdir()
    (src / "license_tool.py").write_text("stub", encoding="utf-8")
    monkeypatch.setattr(package, "ROOT", tmp_path)
    with pytest.raises(RuntimeError, match="缺少独立授权程序 exe"):
        package.build("issuer")


def test_maintainer_mode_removed():
    """维护者包模式已移除，CLI 只接受 deploy / issuer。"""
    with pytest.raises(SystemExit):
        package.main(["maintainer"])


def test_builtin_recognizer_model_is_packaged():
    """内置识别模型随 deploy 包发布；识别器目录裁到最小文件集。"""
    builtin = str(ROOT / "recognizers" / "40108-20261108")
    names = ["plugin.py", "train.py", "model.joblib", "meta.json",
             "detector.py", "dataset.py", "README.md"]

    deploy = _deploy_ignore(builtin, names)
    assert {"plugin.py", "train.py", "model.joblib", "meta.json"}.isdisjoint(deploy)
    assert {"detector.py", "dataset.py", "README.md"} <= deploy


def test_deploy_drops_whole_algorithms_tree():
    """代码已编进 pyd，deploy 连 algorithms/ 源码目录整包丢弃。"""
    root = str(ROOT)
    assert "algorithms" in _deploy_ignore(root, ["algorithms", "recognizers"])


def test_compile_sources_keeps_recognizer_markers(tmp_path):
    """识别器 plugin.py/train.py 不编成 pyc，发现机制靠物理文件存在。"""
    stage = tmp_path / "stage"
    marker = stage / "recognizers" / "40108-20261108" / "plugin.py"
    marker.parent.mkdir(parents=True)
    marker.write_text("SPEC = {}\n")
    other = stage / "recognizers" / "40108-20261108" / "detector.py"
    other.write_text("X = 1\n")

    package.compile_sources_to_pyc(stage)

    assert marker.exists() and not marker.with_suffix(".pyc").exists()
    assert not other.exists() and other.with_suffix(".pyc").exists()


def test_workflow_artifacts_not_packaged():
    """工作流目录与技能锁文件不随包发布；deploy 另排除根 README、.git*、node_modules。"""
    root = str(ROOT)
    common = [".claude", ".agents", ".comet", ".superpowers", "openspec",
              "skills-lock.json", ".workbuddy"]
    ignored = _deploy_ignore(root, common + ["build"])
    assert set(common) <= ignored
    assert "build" in ignored
    assert "build" not in _deploy_ignore(root + "/build/nuitka-yyzj", ["yyzj.cp310-win_amd64.pyd"])

    extra = ["README.md", ".gitattributes", ".gitignore", ".git", "node_modules",
             "build-packages.bat", "git-package.bat", "requirements.txt"]
    assert set(extra) <= _deploy_ignore(root, extra)
    assert "node_modules" in _deploy_ignore(str(ROOT / "web"), ["node_modules"])
    assert "requirements.txt" in _deploy_ignore(root, ["requirements.txt"])

    raw_datas = str(ROOT / "datas")
    datas = _deploy_ignore(raw_datas, [
        "40108工作面矿压数据_左前立柱.xlsx", "40109总推进距离矿压数据.xlsx",
        "40109历史_1-400刀.xlsx", "40109mock_401-422刀.xlsx",
    ])
    assert {"40108工作面矿压数据_左前立柱.xlsx", "40109总推进距离矿压数据.xlsx"} <= datas
    assert "40109历史_1-400刀.xlsx" not in datas
    assert "40109mock_401-422刀.xlsx" not in datas

    dist_assets = str(ROOT / "web" / "dist" / "assets")
    web_files = _deploy_ignore(dist_assets, ["app.js", "app.js.gz", "index.html.gz"])
    assert {"app.js.gz", "index.html.gz"} <= web_files
    assert "app.js" not in web_files


def test_algorithm_package_excludes_are_declared_in_registry():
    pb_models = str(ROOT / "algorithms" / "pb_hgb" / "models")
    ignored = _deploy_ignore(pb_models, ["hgb.joblib", "params_5min.json"])
    assert "hgb.joblib" in ignored
    assert "params_5min.json" not in ignored

    pinn_cache = str(ROOT / "algorithms" / "pinn" / "artifacts" / "cache")
    ignored = _deploy_ignore(pinn_cache, ["preproc_x.npz", "keep.pt"])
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
