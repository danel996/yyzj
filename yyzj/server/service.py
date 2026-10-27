"""服务进程的业务流水线：接入 → 质检 → 入库 → 评分上一次预测 → 预测下一刀 → 生成推送消息。

阻塞操作（SQLite、TF 推理）在线程中执行，返回 (type, data) 消息列表，由事件循环统一推送。
"""
from __future__ import annotations

import hashlib
import threading
from collections import deque
from datetime import datetime

import numpy as np

from yyzj.config import Config
from yyzj.core import bundle, data, features as fe
from yyzj.core.evaluate import metrics
from yyzj.core.quality import BLOCKING, check_cut
from yyzj.storage.db import Db, now, to_json_values
from yyzj.trainer.core import REVIEW_MODES, load_settings

# 连续多少刀实测 MAE 高于基线就告警（不自动回滚，见 README 2.6）
REGRESS_RUN = 2


def _sampled_cut(cut_no, sample_rate) -> bool:
    """按 cut_no 的哈希做确定性抽样：重放/补数时同一刀结论一致，便于事后复算。"""
    rate = max(0.0, min(1.0, float(sample_rate)))
    if rate <= 0:
        return False
    if rate >= 1:
        return True
    bucket = int.from_bytes(hashlib.md5(str(int(cut_no)).encode()).digest()[:8], "big") % 10000
    return bucket < int(rate * 10000)


def _review_status(cfg: Config, qc: dict, mode: str, cut_no) -> tuple[str, str | None]:
    """hybrid 风险升级判定；返回 (status, review_reason)。

    顺序与改造方案一致：质检拦截 / manual > 自动剔除占比 > 确定性抽样 > 自动通过。
    regression / deviation 需要评分后才能判断，由 ingest_cut 在评分后回写状态。
    """
    if not qc["ok"]:
        rule = next((i["rule"] for i in qc.get("issues", []) if i["rule"] in BLOCKING), "blocked")
        return "pending", rule
    if mode == "manual":
        return "pending", "manual"
    n = cfg.face.n_supports
    if n and len(qc.get("excluded") or []) / n > cfg.review.upgrade_excluded_ratio:
        return "pending", "excluded_ratio"
    if _sampled_cut(cut_no, cfg.review.sample_rate):
        return "pending", "sampled"
    return "auto_approved", None



class Service:
    def __init__(self, cfg: Config, db: Db, source=None):
        self.cfg, self.db, self.source = cfg, db, source
        self.face = cfg.face.id
        self.model = None
        self.model_meta: dict | None = None
        self.model_lock = threading.Lock()
        self.ingest_lock = threading.Lock()
        self.alerts: deque = deque(maxlen=50)
        self.latest_prediction: dict | None = None
        self.last_event_id = db.last_event_id()
        self._backlog_on = False      # 积压告警只在越过阈值时发一次，避免每刀重复
        self._regress_run = 0

    # ---------- 设置 ----------
    def settings(self) -> dict:
        return load_settings(self.cfg, self.db)

    def put_settings(self, values: dict) -> dict:
        """写入运行设置并返回合并后的完整设置；review_mode 只接受 hybrid / manual。"""
        if "review_mode" in values and values["review_mode"] not in REVIEW_MODES:
            raise ValueError(f"review_mode 只能是 {' / '.join(REVIEW_MODES)}")
        self.db.put_settings(values)
        return self.settings()

    # ---------- 模型 ----------
    def reload_model(self, force=False) -> bool:
        """active 版本变化时热加载，返回是否发生切换。"""
        active = self.db.active_version(self.face)
        if active is None:
            return False
        if not force and self.model_meta and self.model_meta["version"] == active["version"]:
            return False
        ens, meta = bundle.load(self.cfg.models_dir, active["version"])
        with self.model_lock:
            self.model, self.model_meta = ens, {**meta, "status": active["status"]}
        return True

    def model_info(self) -> dict | None:
        m = self.model_meta
        if not m:
            return None
        # 模型陈旧度：供大屏判断“训练是否静默停摆”，不新增表结构
        created = m.get("created_at")
        age_hours = None
        if created:
            try:
                age_hours = round((datetime.now() - datetime.fromisoformat(created)).total_seconds() / 3600, 2)
            except (TypeError, ValueError):
                age_hours = None
        train_to = m.get("train_to_cut")
        behind_cuts = None
        if train_to is not None:
            behind_cuts = max(0, self.db.max_cut(self.face) - int(train_to))
        return {"version": m["version"], "mode": m.get("mode"), "metrics": m.get("metrics"),
                "train_to_cut": train_to, "includes_sim": m.get("includes_sim"),
                "created_at": created, "age_hours": age_hours, "behind_cuts": behind_cuts}

    def _require_model(self):
        if self.model is None:
            raise RuntimeError("模型未加载，请先运行 pixi run bootstrap")
        return self.model, self.model_meta["version"]

    # ---------- 预测 ----------
    def predict_from_db(self, horizon=1) -> tuple[np.ndarray, dict, str]:
        ens, ver = self._require_model()
        cuts = self.db.recent_cuts(self.face, fe.INFER_WINDOW)
        if len(cuts) < ens.lags:
            raise RuntimeError("历史数据不足")
        V, dt, inv = data.matrix_from_cuts(cuts, self.cfg, training=False)
        return ens.predict_next(V, dt, horizon, inv=inv), cuts[-1], ver

    def predict_from_history(self, history: list[dict], horizon=1) -> tuple[np.ndarray, str]:
        ens, ver = self._require_model()
        rows = [{"values": h["values"], "cut_time": h.get("cut_time"), "status": "approved", "excluded": []}
                for h in history]
        if len(rows) < ens.lags:
            raise ValueError(f"history 至少需要 {ens.lags} 刀")
        V, dt, inv = data.matrix_from_cuts(rows, self.cfg, training=False)
        return ens.predict_next(V, dt, horizon, inv=inv), ver

    def refresh_prediction(self) -> list:
        """用最新数据预测下一刀，缓存并返回推送消息。对外只承诺下一步（horizon=1）。"""
        if self.model is None or self.db.max_cut(self.face) == 0:
            return []
        y, last, ver = self.predict_from_db(1)
        target = last["cut_no"] + 1
        self.db.save_prediction(self.face, target, last["cut_no"], ver, y[0])
        self.latest_prediction = {"model_version": ver, "base_cut": last["cut_no"], "target_cut": target,
                                  "target_distance_m": round((last["distance_m"] or 0) + self.cfg.face.step_m, 3),
                                  "values": to_json_values(y[0]), "created_at": now()}
        msgs = [("prediction", self.latest_prediction)]
        s = self.settings()
        hi = [(i + 1, v) for i, v in enumerate(y[0]) if v >= s["danger_mpa"]]
        if hi:
            msgs += self._alert(1, "prediction", f"【压力预测】第 {target} 刀预计 {len(hi)} 个支架超过危险阈值 "
                                f"{s['danger_mpa']} MPa（{self._fmt(hi)}）")
        return msgs

    # ---------- 告警 ----------
    @staticmethod
    def _fmt(items, k=4):
        top = sorted(items, key=lambda x: -x[1])[:k]
        s = "、".join(f"#{i} {v:.1f}" for i, v in top)
        return s + (" 等" if len(items) > k else "")

    def _alert(self, level, source, msg) -> list:
        a = {"time": now()[11:], "level": level, "source": source, "msg": msg}
        self.alerts.appendleft(a)
        # 写入 events 供其他进程/事后核对；poll_events 会跳过自己写的 alert，避免重复推送。
        # 水位线只推进到自己写入的这条，不跳过期间训练器写入的事件。
        self.last_event_id = max(self.last_event_id, self.db.add_event("alert", a))
        return [("alert", a)]

    # ---------- 接入 ----------
    def _status_for(self, qc, mode, cut_no) -> tuple[str, str | None]:
        """hybrid 风险升级：质检拦截/人工/剔除占比/抽样；回归与偏差在评分后回写。"""
        return _review_status(self.cfg, qc, mode, cut_no)

    def ingest_cut(self, cut: dict, source_tag: str) -> list:
        """处理新到的一刀，返回推送消息。重复刀号忽略。"""
        s = self.settings()
        prev = self.db.prev_cuts(self.face, cut["cut_no"], 5)
        qc = check_cut(cut["values"], prev, cut, self.cfg)
        status, review_reason = self._status_for(qc, s["review_mode"], cut["cut_no"])
        qc["review_reason"] = review_reason
        excluded = qc["excluded"] if status != "rejected" else []
        if not self.db.insert_cut(self.face, cut["cut_no"], cut["distance_m"], cut["cut_time"], cut["values"],
                                  source_tag, status, qc, excluded):
            return []
        msgs = [("reading", {**cut, "status": status, "source": source_tag, "qc": qc, "excluded": excluded})]

        # 评分：本刀实测 vs 之前对本刀的预测，以及沿用上一刀基线
        pred = self.db.get_prediction(self.face, cut["cut_no"])
        escalate_reason = None
        dev_hit = 0
        if pred and prev:
            real = data.clean(np.array([np.nan if v is None else v for v in cut["values"]]), self.cfg)
            p = np.array([np.nan if v is None else v for v in pred["values"]], dtype=float)
            last, _, _ = data.matrix_from_cuts(prev[-1:], self.cfg, training=False)
            m, b = metrics(real, p), metrics(real, last[0])
            if m["mae"] is not None:
                self.db.score_prediction(self.face, cut["cut_no"], m["mae"], b["mae"])
                live = self.db.live_mae(self.face)
                msgs.append(("evaluation", {"cut_no": cut["cut_no"], "model_version": pred["model_version"],
                                            "mae": m["mae"], "baseline_mae": b["mae"], "live": live}))
                msgs += self._check_regression(m["mae"], b["mae"], cut["cut_no"])
                r = self.cfg.review
                if r.escalate_on_regression and self._regress_run >= REGRESS_RUN:
                    escalate_reason = "regression"
                elif r.dev_supports > 0 and r.dev_mpa > 0:
                    valid = np.isfinite(real) & np.isfinite(p)
                    dev_hit = int(np.sum(valid & (np.abs(real - p) >= r.dev_mpa)))
                    if dev_hit >= r.dev_supports:
                        escalate_reason = "deviation"

        # 回归/偏差判据要等评分才知道：命中时把已自动通过的当刀回写为待审
        if escalate_reason and status == "auto_approved":
            qc["review_reason"] = escalate_reason
            self.db.set_cut_status(self.face, cut["cut_no"], "pending", qc)
            status = "pending"
            for m in msgs:
                if m[0] == "reading":
                    m[1]["status"] = "pending"
                    m[1]["qc"] = qc
            if escalate_reason == "deviation":
                msgs += self._alert(1, "review", f"【审核升级】第 {cut['cut_no']} 刀预测偏差过大"
                                    f"（{dev_hit} 个支架 ≥ {self.cfg.review.dev_mpa} MPa），已转入待处理")

        vals = data.clean(np.array([np.nan if v is None else v for v in cut["values"]]), self.cfg)
        danger = [(i + 1, v) for i, v in enumerate(vals) if v >= s["danger_mpa"]]
        warn = [(i + 1, v) for i, v in enumerate(vals) if s["warn_mpa"] <= v < s["danger_mpa"]]
        if danger:
            msgs += self._alert(2, "reading", f"【液压支架】第 {cut['cut_no']} 刀 {len(danger)} 个支架超过危险阈值 "
                                f"{s['danger_mpa']} MPa（{self._fmt(danger)}）")
        elif warn:
            msgs += self._alert(1, "reading", f"【液压支架】第 {cut['cut_no']} 刀 {len(warn)} 个支架超过预警阈值 "
                                f"{s['warn_mpa']} MPa（{self._fmt(warn)}）")
        if not qc["ok"]:
            msgs += self._alert(1, "qc", f"【数据异常】第 {cut['cut_no']} 刀：" + "；".join(
                i["msg"] for i in qc["issues"] if i["rule"] in ("invalid", "over_range", "order", "shape", "excluded"))
                + "，已转入待处理")
        elif excluded:
            msgs += self._alert(0, "qc", f"第 {cut['cut_no']} 刀有 {len(excluded)} 个支架读数异常，"
                                f"已自动忽略（#{' #'.join(str(x) for x in excluded[:8])}"
                                f"{' 等' if len(excluded) > 8 else ''}）")
        if status == "pending":
            msgs.append(("review_pending", self.pending_info(cut["cut_no"])))
            msgs += self._check_backlog()
        return msgs + self.refresh_prediction()

    def _check_regression(self, mae, baseline_mae, cut_no) -> list:
        """连续 REGRESS_RUN 刀实测 MAE 高于“沿用上一刀”基线 → 告警，不自动回滚。"""
        if baseline_mae is not None and mae > baseline_mae:
            self._regress_run += 1
        else:
            self._regress_run = 0
        if self._regress_run == REGRESS_RUN:
            return self._alert(1, "model", f"【模型回归】第 {cut_no} 刀起连续 {REGRESS_RUN} 刀实测 MAE 高于"
                                f"“沿用上一刀”基线（本刀 {mae:.2f} vs {baseline_mae:.2f} MPa），"
                                f"未自动回滚，请检查模型与数据")
        return []

    def poll_source(self) -> list:
        if self.source is None:
            return []
        with self.ingest_lock:
            msgs = []
            for cut in self.source.fetch(self.db.max_cut(self.face)):
                msgs += self.ingest_cut(cut, self.source.tag)
            return msgs

    # ---------- 审核 ----------
    def pending_count(self) -> int:
        return self.db.count_status(self.face, "pending")

    def pending_info(self, cut_no=None) -> dict:
        n = self.pending_count()
        out = {"pending_count": n, "pending_backlog": n >= self.cfg.review.pending_block_alert,
               "pending_threshold": self.cfg.review.pending_block_alert}
        if cut_no is not None:
            out["cut_no"] = cut_no
        return out

    def _check_backlog(self) -> list:
        """待处理积压越过阈值时告警一次；降回阈值以下后重新武装。"""
        n = self.pending_count()
        limit = self.cfg.review.pending_block_alert
        if n >= limit and not self._backlog_on:
            self._backlog_on = True
            return self._alert(1, "review", f"【待处理积压】{n} 刀待处理，已达上限 {limit} 刀，"
                                f"训练只使用已确认的数据，模型将停在当前时间点，请尽快处理")
        if n < limit:
            self._backlog_on = False
        return []

    def review(self, cut_no, action, reviewer, exclude=None, reason=None) -> dict:
        """exclude=None 保留本刀原有的剔除支架（含质检自动剔除）；传列表则整体替换。"""
        c = self.db.get_cut(self.face, cut_no)
        if c is None:
            raise KeyError(cut_no)
        n = self.cfg.face.n_supports
        status = "approved" if action == "approve" else "rejected"
        if status == "approved":
            ex = c["excluded"] if exclude is None else [int(s) for s in exclude]
            if any(not 1 <= s <= n for s in ex):
                raise ValueError(f"支架号需在 1–{n}")
        else:
            ex = []
        self.db.review_cut(self.face, cut_no, status, reviewer, reason, ex)
        if status != "approved":
            self._backlog_on = self.pending_count() >= self.cfg.review.pending_block_alert
        return self.db.get_cut(self.face, cut_no)

    # ---------- 训练器事件 ----------
    def poll_events(self) -> list:
        msgs = []
        for e in self.db.events_after(self.last_event_id):
            self.last_event_id = e["id"]
            if e["type"] in ("model_updated", "alert"):   # alert 由本进程自己推送过
                continue
            msgs.append((e["type"], e["data"]))
        # 以 active 版本为准热加载（训练器上线、大屏回滚、purge-sim 都会改变它）
        if self.reload_model():
            msgs.append(("model_updated", self.model_info()))
            msgs += self.refresh_prediction()
        return msgs

    # ---------- 状态 ----------
    def status(self) -> dict:
        latest = self.db.recent_cuts(self.face, 1)
        return {
            "face_id": self.face,
            "n_supports": self.cfg.face.n_supports,
            "latest_cut": ({k: latest[0][k] for k in ("cut_no", "distance_m", "cut_time", "status", "source")}
                           if latest else None),
            "model": self.model_info(),
            "live_mae": self.db.live_mae(self.face),
            **self.pending_info(),
            "source": self.source.tag if self.source else None,
            "settings": self.settings(),
        }
