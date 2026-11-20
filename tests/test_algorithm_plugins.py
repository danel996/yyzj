"""算法注册表/plugin 契约：新增算法必须提供统一接口。"""
from algorithms.registry import ALGORITHM_SPECS as REGISTRY_SPECS
from algorithms.registry import DEFAULT_ALGORITHM
from yyzj.config import AlgorithmCfg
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


def test_core_reads_registry_and_generates_algorithm_switches():
    assert ALGORITHM_SPECS is REGISTRY_SPECS
    cfg = AlgorithmCfg()
    for name in ALGORITHM_SPECS:
        assert hasattr(cfg, name)
    assert cfg.primary == DEFAULT_ALGORITHM
