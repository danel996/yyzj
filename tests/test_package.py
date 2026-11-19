"""打包脚本：根目录 .pixi 与子目录 .pixi 的取舍。"""
from scripts.package import ROOT, _ignore_factory


def test_nested_pixi_excluded_in_both_modes():
    nested = str(ROOT / "LightGBM")
    for mode in ("dev", "deploy"):
        ignored = _ignore_factory(mode)(nested, [".pixi", "main.py"])
        assert ".pixi" in ignored
        assert "main.py" not in ignored


def test_root_pixi_only_kept_in_deploy():
    root = str(ROOT)
    assert ".pixi" in _ignore_factory("dev")(root, [".pixi", "README.md"])
    assert ".pixi" not in _ignore_factory("deploy")(root, [".pixi", "README.md"])


def test_builtin_recognizer_model_is_packaged():
    """内置识别模型随包发布；现有规则只排除 PB_HGB/models/*.joblib。"""
    builtin = str(ROOT / "recognizers" / "40108-20261108")
    for mode in ("dev", "deploy"):
        ignored = _ignore_factory(mode)(builtin, ["model.joblib", "meta.json", "README.md"])
        assert "model.joblib" not in ignored
        assert "meta.json" not in ignored
        assert "README.md" not in ignored
