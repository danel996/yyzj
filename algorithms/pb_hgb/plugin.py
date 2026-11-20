"""PB_HGB 统一算法接口（训练器/服务通过本模块调用）。"""
from __future__ import annotations

from algorithms.pb_hgb import bundle, models
from algorithms.pb_hgb.predictor import PbHgbPredictor
from yyzj.core import data


def build_ctx(cfg, db, cuts):
    V, dt, inv = data.matrix_from_cuts(cuts, cfg, training=True)
    return {"n": len(V), "V": V, "dt": dt, "inv": inv}


def train(cfg, ctx, first, mode, base=None, log=print):
    return models.train_bundle(ctx["V"][:first], ctx["dt"][:first], cfg, base=base,
                               log=log, inv=ctx["inv"][:first], cancel=ctx.get("cancel"))


def refit(cfg, model, ctx, log=print):
    return models.refit(model, ctx["V"], ctx["dt"], cfg, inv=ctx["inv"],
                        log=log, cancel=ctx.get("cancel"))


def evaluate(cfg, model, ctx, first):
    return models.evaluate_on(model, ctx["V"], ctx["dt"], first, ctx["inv"])


def save(model, models_dir, version, info, files=None):
    return bundle.save(model, models_dir, version, info, files)


def load(models_dir, version):
    return bundle.load(models_dir, version)


def make_predictor(cfg, db, model, version):
    n = int(cfg.face.n_supports)
    if len(model.means) != n:
        raise ValueError(f"PB_HGB 模型支架数 {len(model.means)} 与当前面 {n} 不一致")
    expected = int(model.lags) + 20
    if int(model.n_features) and int(model.n_features) != expected:
        raise ValueError(f"PB_HGB 特征数 {model.n_features} 与 lags+20={expected} 不一致")
    return PbHgbPredictor(cfg=cfg, db=db, model=model, version=version)
