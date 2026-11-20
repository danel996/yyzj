"""LightGBM 统一算法接口（训练器/服务通过本模块调用）。"""
from __future__ import annotations

from algorithms.lightgbm import adapter, bundle
from algorithms.lightgbm.predictor import LightGbmPredictor


def build_ctx(cfg, db, cuts):
    ctx = adapter.build_ctx(cfg, db, cuts)
    ctx["cuts"] = cuts
    return ctx


def train(cfg, ctx, first, mode, base=None, log=print):
    return adapter.train_model(cfg, ctx, first, mode, base=base, log=log)


def refit(cfg, model, ctx, log=print):
    return adapter.refit_model(cfg, model, ctx, log=log)


def evaluate(cfg, model, ctx, first):
    return adapter.evaluate_on(cfg, model, ctx, first)


def save(model, models_dir, version, info, files=None):
    return bundle.save(model, models_dir, version, info, files)


def load(models_dir, version):
    return bundle.load(models_dir, version)


def make_predictor(cfg, db, model, version):
    return LightGbmPredictor(cfg=cfg, db=db, model=model, version=version)
