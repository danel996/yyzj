"""算法注册表/plugin 契约：新增算法必须提供统一接口。"""
from yyzj.core.algorithm_spec import ALGORITHM_SPECS

REQUIRED = ("build_ctx", "train", "refit", "evaluate", "save", "load", "make_predictor")


def test_every_registered_algorithm_exposes_plugin_contract():
    for name, spec in ALGORITHM_SPECS.items():
        plugin = spec.load_plugin()
        for fn in REQUIRED:
            assert callable(getattr(plugin, fn, None)), f"{name} 缺少 plugin.{fn}"
        assert spec.required_files, f"{name} 未声明版本必需文件"
        assert spec.title


def test_plugin_import_is_lazy_and_cached():
    spec = ALGORITHM_SPECS["LightGBM"]
    assert spec.load_plugin() is spec.load_plugin()
