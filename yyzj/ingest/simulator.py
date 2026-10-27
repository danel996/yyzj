"""仿真“对方数据库”：按 40109 历史统计特征持续写入新刀数据。

python -m yyzj.ingest.simulator [--interval 10] [--scenario normal|faulty] [--count N] [--reset]

模型：压力 = 支架基线 + 支架响应系数 × 全工作面因子 + 支架残差
  全工作面因子 = AR(1) 波动 + 周期来压脉冲；残差 = 时间 AR(1) × 相邻支架相关噪声
  传感器异常（-1、移架低压、卡死）按每个支架的马尔可夫状态注入，比例与持续时间取自历史。
"""
from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import sqlalchemy as sa

from yyzj.config import Config, load_config
from yyzj.core import data as dt_
from yyzj.ingest.sources import remote_table

PULSE = np.array([0.3, 0.7, 1.0, 0.9, 0.7, 0.45, 0.25])
ANOMALIES = ("invalid", "low", "stuck")


def _ac1(x: np.ndarray) -> float:
    x = x - np.nanmean(x)
    a, b = x[:-1], x[1:]
    ok = np.isfinite(a) & np.isfinite(b)
    return float(np.corrcoef(a[ok], b[ok])[0, 1]) if ok.sum() > 3 else 0.0


@dataclass
class SimParams:
    base: np.ndarray
    loading: np.ndarray
    resid_std: np.ndarray
    face_phi: float
    face_std: float          # AR 部分平稳标准差
    period: int
    pulse_amp: float
    resid_rho: float
    kernel_w: float
    p_enter: dict
    p_stay: dict
    intervals_h: np.ndarray
    last_cut: dict           # 历史最后一刀（cut_no, distance_m, cut_time, values）


def fit(cfg: Config) -> SimParams:
    tb = dt_.load_history(cfg)
    raw = tb.values
    H = dt_.clean(raw, cfg)
    base = np.nanmedian(H, axis=0)
    base = np.where(np.isfinite(base), base, np.nanmedian(H))
    D = H - base
    face = np.nanmean(D, axis=1)

    load = np.array([np.nansum(face * D[:, s]) / np.nansum(face ** 2 * np.isfinite(D[:, s]))
                     for s in range(D.shape[1])])
    load = pd.Series(np.clip(np.nan_to_num(load, nan=1.0), 0.3, 2.0)).rolling(5, center=True, min_periods=1).mean().to_numpy()

    R = D - load[None, :] * face[:, None]
    resid_std = np.nanstd(R, axis=0)
    resid_std = np.where(np.isfinite(resid_std), resid_std, np.nanmedian(resid_std))
    a, b = R[:-1].ravel(), R[1:].ravel()
    ok = np.isfinite(a) & np.isfinite(b)
    rho = float(np.clip(np.corrcoef(a[ok], b[ok])[0, 1], 0.0, 0.95))
    a, b = R[:, :-1].ravel(), R[:, 1:].ravel()
    ok = np.isfinite(a) & np.isfinite(b)
    c1 = float(np.clip(np.corrcoef(a[ok], b[ok])[0, 1], 0.0, 0.6))
    w = 0.0 if c1 < 1e-3 else (1 - np.sqrt(1 - 2 * c1 ** 2)) / (2 * c1)

    x = np.nan_to_num(face - np.nanmean(face))
    acf = [np.corrcoef(x[:-k], x[k:])[0, 1] for k in range(1, 30)]
    period = int(np.argmax(acf[7:25]) + 8)
    var = float(np.nanvar(face))
    pulse_amp = float(np.sqrt(0.45 * var * period / np.sum(PULSE ** 2)))

    masks = {"invalid": raw == cfg.clean.invalid_value,
             "low": (raw >= 0) & (raw < cfg.clean.min_valid_mpa)}
    st = np.zeros_like(raw, dtype=bool)
    st[1:] = (np.diff(raw, axis=0) == 0) & (raw[1:] >= cfg.clean.min_valid_mpa)
    masks["stuck"] = st
    p_enter, p_stay = {}, {}
    for k, m in masks.items():
        p = float(m.mean())
        prev, cur = m[:-1], m[1:]
        stay = float((prev & cur).sum() / max(prev.sum(), 1))
        p_stay[k] = min(stay, 0.95)
        p_enter[k] = p * (1 - p_stay[k]) / max(1 - p, 1e-6)

    iv = dt_.interval_hours(tb.cut_time)[1:]
    return SimParams(
        base=base, loading=load, resid_std=resid_std, face_phi=float(np.clip(_ac1(face), 0, 0.95)),
        face_std=float(np.sqrt(0.55 * var)), period=period, pulse_amp=pulse_amp, resid_rho=rho,
        kernel_w=float(w), p_enter=p_enter, p_stay=p_stay, intervals_h=iv[iv > 0],
        last_cut={"cut_no": int(tb.cut_no[-1]), "distance_m": float(tb.distance_m[-1]),
                  "cut_time": tb.cut_time[-1], "values": raw[-1].tolist()},
    )
class Generator:
    def __init__(self, p: SimParams, n_supports: int, step_m: float, seed: int = 42, scenario: str = "normal",
                 start: dict | None = None):
        self.p, self.S, self.step = p, n_supports, step_m
        self.rng = np.random.default_rng(seed)
        self.faulty = scenario == "faulty"
        last = start or p.last_cut
        self.cut_no = int(last["cut_no"])
        self.distance = float(last["distance_m"])
        self.time = datetime.strptime(last["cut_time"], "%Y-%m-%d %H:%M:%S")
        self.prev_raw = np.array([np.nan if v is None else v for v in last["values"]], dtype=float)
        self.g = 0.0
        self.e = np.zeros(n_supports)
        self.pulse_queue: list[float] = []
        self.next_pulse = int(self.rng.integers(2, p.period))
        self.state = {k: np.zeros(n_supports, dtype=bool) for k in ANOMALIES}
        self.dead: dict[int, int] = {}      # faulty 场景：整支架失效剩余刀数

    def _probs(self, k):
        f = 4.0 if self.faulty else 1.0
        return min(self.p.p_enter[k] * f, 0.3), self.p.p_stay[k]

    def step_cut(self) -> dict:
        p, rng, S = self.p, self.rng, self.S
        # 全工作面因子
        self.g = p.face_phi * self.g + np.sqrt(1 - p.face_phi ** 2) * p.face_std * rng.standard_normal()
        self.next_pulse -= 1
        if self.next_pulse <= 0:
            amp = p.pulse_amp * rng.uniform(0.75, 1.25)
            self.pulse_queue = [amp * x for x in PULSE]
            self.next_pulse = max(6, int(round(p.period + rng.normal(0, 0.8))))
        pulse = self.pulse_queue.pop(0) if self.pulse_queue else 0.0
        face = self.g + pulse
        # 支架残差：空间相关噪声 + 时间 AR(1)
        z = rng.standard_normal(S + 2)
        sp = (p.kernel_w * z[:-2] + z[1:-1] + p.kernel_w * z[2:]) / np.sqrt(1 + 2 * p.kernel_w ** 2)
        self.e = p.resid_rho * self.e + np.sqrt(1 - p.resid_rho ** 2) * sp
        v = p.base + p.loading * face + p.resid_std * self.e
        v = np.clip(v, 8.0, 58.0)

        # 传感器异常
        for k in ANOMALIES:
            enter, stay = self._probs(k)
            u = rng.random(S)
            self.state[k] = np.where(self.state[k], u < stay, u < enter)
        out = np.round(v, 1)
        out[self.state["low"]] = np.round(rng.uniform(0.2, 4.9, self.state["low"].sum()), 1)
        stuck = self.state["stuck"] & np.isfinite(self.prev_raw) & (self.prev_raw >= 5)
        out[stuck] = self.prev_raw[stuck]
        out[self.state["invalid"]] = -1.0
        if self.faulty:
            if rng.random() < 0.08:
                for s in rng.choice(S, size=int(rng.integers(5, 15)), replace=False):
                    self.dead[int(s)] = int(rng.integers(2, 6))
            if rng.random() < 0.05:
                idx = rng.choice(S, size=int(rng.integers(10, 20)), replace=False)
                out[idx] = np.round(np.clip(out[idx] + rng.choice([-1, 1], len(idx)) * rng.uniform(16, 25, len(idx)), 6, 59), 1)
            for s in list(self.dead):
                out[s] = -1.0
                self.dead[s] -= 1
                if self.dead[s] <= 0:
                    del self.dead[s]
        self.prev_raw = out.copy()

        self.cut_no += 1
        self.distance = round(self.distance + self.step, 3)
        self.time += timedelta(hours=float(rng.choice(p.intervals_h)))
        return {"cut_no": self.cut_no, "distance_m": self.distance,
                "cut_time": self.time.strftime("%Y-%m-%d %H:%M:%S"), "values": out.tolist()}


class RemoteWriter:
    """把生成的刀写入仿真库（结构同对方宽表）。"""

    def __init__(self, cfg: Config, url: str | None = None, reset: bool = False):
        self.cfg = cfg
        self.engine = sa.create_engine(cfg.sqlite_url(url or cfg.simulator.url))
        meta = sa.MetaData()
        self.table = remote_table(meta, cfg)
        if reset:
            meta.drop_all(self.engine)
        meta.create_all(self.engine)

    def last(self) -> dict | None:
        s = self.cfg.source
        t = self.table
        with self.engine.connect() as c:
            r = c.execute(sa.select(t).order_by(t.c[s.cut_col].desc()).limit(1)).fetchone()
        if r is None:
            return None
        return {"cut_no": r[0], "distance_m": r[1], "cut_time": r[2], "values": list(r[3:])}

    def write(self, cut: dict):
        s = self.cfg.source
        row = {s.cut_col: cut["cut_no"], s.distance_col: cut["distance_m"], s.time_col: cut["cut_time"]}
        row.update({s.support_col.format(i=i + 1): v for i, v in enumerate(cut["values"])})
        with self.engine.begin() as c:
            c.execute(self.table.insert().values(**row))


def main(argv=None):
    ap = argparse.ArgumentParser(description="仿真对方数据库，持续写入假数据")
    ap.add_argument("--interval", type=float, help="每刀间隔秒数（默认取配置）")
    ap.add_argument("--scenario", choices=["normal", "faulty"])
    ap.add_argument("--count", type=int, default=0, help="生成 N 刀后退出，0 表示一直运行")
    ap.add_argument("--reset", action="store_true", help="清空仿真库后重新开始")
    ap.add_argument("--seed", type=int)
    args = ap.parse_args(argv)

    cfg = load_config()
    sc = cfg.simulator
    interval = sc.interval_seconds if args.interval is None else args.interval
    writer = RemoteWriter(cfg, reset=args.reset)
    params = fit(cfg)
    gen = Generator(params, cfg.face.n_supports, cfg.face.step_m, seed=args.seed or sc.seed,
                    scenario=args.scenario or sc.scenario, start=writer.last())
    print(f"仿真库 {cfg.sqlite_url(sc.url)}，从第 {gen.cut_no + 1} 刀开始，间隔 {interval}s，"
          f"场景 {args.scenario or sc.scenario}，来压周期约 {params.period} 刀", flush=True)
    n = 0
    try:
        while not args.count or n < args.count:
            cut = gen.step_cut()
            writer.write(cut)
            n += 1
            vals = np.array(cut["values"])
            ok = vals >= cfg.clean.min_valid_mpa
            print(f"第 {cut['cut_no']} 刀  {cut['distance_m']:.3f} m  {cut['cut_time']}  "
                  f"均值 {vals[ok].mean():.1f} MPa  无效 {(~ok).sum()}", flush=True)
            if interval > 0 and (not args.count or n < args.count):
                time.sleep(interval)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
