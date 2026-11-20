"""PINN 统一算法接口（训练器/服务通过本模块调用）。

默认在当前工作面历史数据上训练；`bootstrap_import` 只保留为旧 40109 交付包迁移入口。
`refit` 默认沿用训练阶段权重（`cfg.pinn.refit="none"`），避免训练成本翻倍。
"""
from __future__ import annotations

from algorithms.pinn import adapter, bundle
from algorithms.pinn.predictor import PinnPredictor


def build_ctx(cfg, db, cuts):
    ctx = adapter.build_ctx(cfg, db, cuts, training=True)
    ctx["cuts"] = cuts
    return ctx


def train(cfg, ctx, first, mode, base=None, log=print):
    return adapter.train_face(cfg, ctx, first, mode, base=base, log=log)


def refit(cfg, model, ctx, log=print):
    return adapter.refit_face(cfg, model, ctx, log=log)


def evaluate(cfg, model, ctx, first):
    return adapter.evaluate_on(cfg, model, ctx, first)


def save(model, models_dir, version, info, files=None):
    return bundle.save(model, models_dir, version, info, files)


def load(models_dir, version):
    return bundle.load(models_dir, version)


def make_predictor(cfg, db, model, version):
    return PinnPredictor(cfg=cfg, db=db, model=model, version=version)


def bootstrap_import(cfg, db, models_dir, version, log=print):
    """导入交付包预训练版本，返回 (model, info)；未开启迁移时返回 None。"""
    if not getattr(cfg.pinn, "migrate_pretrained", False):
        return None
    return adapter.import_pretrained(cfg, db, models_dir, version, log=log)
