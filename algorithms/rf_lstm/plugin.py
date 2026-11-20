"""RF_LSTM 统一算法接口（训练器/服务通过本模块调用）。"""
from __future__ import annotations

from algorithms.rf_lstm import bundle, models
from algorithms.rf_lstm.predictor import RfLstmPredictor
from yyzj.core import data


def build_ctx(cfg, db, cuts):
    V, dt, inv = data.matrix_from_cuts(cuts, cfg, training=True)
    return {"n": len(V), "V": V, "dt": dt, "inv": inv}


def train(cfg, ctx, first, mode, base=None, log=print):
    return models.train_ensemble(ctx["V"][:first], ctx["dt"][:first], cfg.train, base=base,
                                 log=log, inv=ctx["inv"][:first], cancel=ctx.get("cancel"))


def refit(cfg, model, ctx, log=print):
    return models.refit(model, ctx["V"], ctx["dt"], cfg.train, inv=ctx["inv"],
                        cancel=ctx.get("cancel"))


def evaluate(cfg, model, ctx, first):
    return models.evaluate_on(model, ctx["V"], ctx["dt"], first, ctx["inv"])


def save(model, models_dir, version, info, files=None):
    return bundle.save(model, models_dir, version, info, files)


def load(models_dir, version):
    return bundle.load(models_dir, version)


def make_predictor(cfg, db, model, version):
    n = int(cfg.face.n_supports)
    if len(model.means) != n:
        raise ValueError(f"RF_LSTM 模型支架数 {len(model.means)} 与当前面 {n} 不一致")
    return RfLstmPredictor(cfg=cfg, db=db, ens=model, version=version)
