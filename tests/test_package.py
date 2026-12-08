"""打包脚本：根目录 .pixi 与子目录 .pixi 的取舍。"""
from scripts.package import ROOT, _ignore_factory


def test_nested_pixi_excluded_in_both_modes():
    nested = str(ROOT / "algorithms" / "lightgbm")
    for mode in ("dev", "deploy"):
        ignored = _ignore_factory(mode)(nested, [".pixi", "main.py"])
        assert ".pixi" in ignored
        assert "main.py" not in ignored


def test_root_pixi_only_kept_in_deploy():
    root = str(ROOT)
    assert ".pixi" in _ignore_factory("dev")(root, [".pixi", "README.md"])
    assert ".pixi" not in _ignore_factory("deploy")(root, [".pixi", "README.md"])


def test_builtin_recognizer_model_is_packaged():
    """内置识别模型随包发布；算法包的排除规则只作用于自己的目录。"""
    builtin = str(ROOT / "recognizers" / "40108-20261108")
    for mode in ("dev", "deploy"):
        ignored = _ignore_factory(mode)(builtin, ["model.joblib", "meta.json", "README.md"])
        assert "model.joblib" not in ignored
        assert "meta.json" not in ignored
        assert "README.md" not in ignored


def test_workflow_artifacts_not_packaged():
    """Claude/Agent/Comet/OpenSpec 工作流目录与技能锁文件不随包发布。"""
    root = str(ROOT)
    names = [".claude", ".agents", ".comet", "openspec", "skills-lock.json", "README.md"]
    for mode in ("dev", "deploy"):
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
