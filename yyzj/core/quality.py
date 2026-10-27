"""单刀数据质检。

规则分两类（阈值默认值见 yyzj/config.py 的 ReviewCfg / CleanCfg）：

- 拦截（blocking）：invalid / over_range / order / shape —— 整刀进待审；
- 自动剔除（exclude）：stuck / jump —— 只把命中的支架本刀视为无效，整刀照常入库。

自动剔除的支架占比超过 max_excluded_ratio 时升级为拦截（记一条 blocking 类型的
excluded 问题），避免半刀传感器同时坏死却整刀入训。
"""
from __future__ import annotations

import numpy as np

from yyzj.config import Config

BLOCKING = ("invalid", "over_range", "order", "shape", "excluded")
EXCLUDING = ("stuck", "jump")


def check_cut(values, prev_cuts: list[dict], cut: dict, cfg: Config) -> dict:
    """values: 本刀原始读数；prev_cuts: 之前若干刀（升序，含 values/distance_m/cut_time/cut_no）。

    返回 {"ok", "issues": [{"rule", "msg", "supports"}], "bad_supports", "excluded"}：
    - ok 为 False 表示命中拦截规则（hybrid 下整刀进待审）；
    - excluded 为自动剔除的支架号（从 1 开始），入库时写入 cuts.excluded。
    """
    r, c = cfg.review, cfg.clean
    v = np.array([np.nan if x is None else x for x in values], dtype=float)
    n = cfg.face.n_supports
    issues = []

    def add(rule, msg, idx=()):
        issues.append({"rule": rule, "msg": msg, "supports": [int(i) + 1 for i in idx]})

    if len(v) != n:
        add("shape", f"支架数 {len(v)} 与工作面 {n} 不一致")
        return {"ok": False, "issues": issues, "bad_supports": [], "excluded": []}

    # ---------- 拦截规则 ----------
    invalid = ~np.isfinite(v) | (v == c.invalid_value)
    if invalid.mean() > r.max_invalid_ratio:
        add("invalid", f"无效读数 {invalid.sum()} 个（{invalid.mean():.1%}）", np.where(invalid)[0])

    over = np.isfinite(v) & ((v < c.invalid_value) | (v > c.max_valid_mpa))
    if over.sum() > r.max_over_range:
        add("over_range", f"超出 [-1, {c.max_valid_mpa}] MPa 的值 {over.sum()} 个", np.where(over)[0])

    if prev_cuts:
        last = prev_cuts[-1]
        if cut.get("cut_no") is not None and last.get("cut_no") is not None \
                and int(cut["cut_no"]) <= int(last["cut_no"]):
            add("order", f"刀号未递增 {last['cut_no']} → {cut['cut_no']}")
        if cut.get("distance_m") is not None and last.get("distance_m") is not None \
                and cut["distance_m"] < last["distance_m"]:
            add("order", f"推进距离倒退 {last['distance_m']} → {cut['distance_m']}")
        if cut.get("cut_time") and last.get("cut_time") and cut["cut_time"] < last["cut_time"]:
            add("order", f"进刀时间倒退 {last['cut_time']} → {cut['cut_time']}")

    # ---------- 自动剔除规则 ----------
    excluded = set()
    if prev_cuts:
        last = prev_cuts[-1]
        pv = np.array([np.nan if x is None else x for x in last["values"]], dtype=float)
        both = np.isfinite(v) & np.isfinite(pv) & (v >= c.min_valid_mpa) & (pv >= c.min_valid_mpa)
        jump = both & (np.abs(v - pv) > r.jump_mpa)
        if jump.any():
            add("jump", f"与上一刀相比突变超过 {r.jump_mpa} MPa 的支架 {jump.sum()} 个，已剔除",
                np.where(jump)[0])
            excluded |= {int(i) + 1 for i in np.where(jump)[0]}

        k = r.stuck_cuts - 1
        if k > 0 and len(prev_cuts) >= k:
            hist = np.array([[np.nan if x is None else x for x in p["values"]] for p in prev_cuts[-k:]],
                            dtype=float)
            stuck = np.isfinite(v) & (v >= c.min_valid_mpa) & np.all(hist == v[None, :], axis=0)
            if stuck.any():
                add("stuck", f"连续 {r.stuck_cuts} 刀读数不变的支架 {stuck.sum()} 个，已剔除",
                    np.where(stuck)[0])
                excluded |= {int(i) + 1 for i in np.where(stuck)[0]}

    if len(excluded) / n > r.max_excluded_ratio:
        add("excluded", f"自动剔除支架 {len(excluded)} 个（{len(excluded) / n:.1%}）超过上限 "
                        f"{r.max_excluded_ratio:.0%}，整刀转待审", [s - 1 for s in sorted(excluded)])

    bad = sorted({s for i in issues for s in i["supports"]})
    ok = not any(i["rule"] in BLOCKING for i in issues)
    return {"ok": ok, "issues": issues, "bad_supports": bad, "excluded": sorted(excluded)}
