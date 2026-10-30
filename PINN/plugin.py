"""PINN 统一算法接口（训练器/服务通过本模块调用）。

PINN 当前使用交付包预训练权重：`bootstrap_import` 负责导入版本，
`train` 明确拒绝平台内重训（`auto_train=False`）。
"""
from __future__ import annotations

from PINN import adapter, bundle
from PINN.predictor import PinnPredictor


def build_ctx(cfg, db, cuts):
    ctx = adapter.build_ctx(cfg, db, cuts, training=True)
    ctx["cuts"] = cuts
    return ctx


def train(cfg, ctx, first, mode, base=None, log=print):
    raise RuntimeError("PINN 当前使用交付包预训练权重，暂不支持在平台内重训")


def refit(cfg, model, ctx, log=print):
    return model


def evaluate(cfg, model, ctx, first):
    return adapter.evaluate_on(cfg, model, ctx, first)


def save(model, models_dir, version, info, files=None):
    return bundle.save(model, models_dir, version, info, files)


def load(models_dir, version):
    return bundle.load(models_dir, version)


def make_predictor(cfg, db, model, version):
    return PinnPredictor(cfg=cfg, db=db, model=model, version=version)


def bootstrap_import(cfg, db, models_dir, version, log=print):
    """导入交付包预训练版本，返回 (model, info)。"""
    return adapter.import_pretrained(cfg, db, models_dir, version, log=log)
