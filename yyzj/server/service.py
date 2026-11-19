"""服务进程的业务流水线：接入 → 质检 → 入库 → 评分上一次预测 → 预测下一刀 → 生成推送消息。

阻塞操作（SQLite、TF 推理）在线程中执行，返回 (type, data) 消息列表，由事件循环统一推送。
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections import deque
from datetime import datetime

import numpy as np

from yyzj.config import Config
from yyzj.core import bundle as core_bundle, data
from yyzj.core.algorithm_spec import validity_report
from yyzj.core.algorithms import (ALGORITHMS, enabled_algorithms, load_predictor,
                                  primary_algorithm, title)
from yyzj.core.evaluate import metrics
from yyzj.core.quality import BLOCKING, check_cut
from yyzj.storage.db import Db, now, to_json_values
from yyzj.trainer.core import REVIEW_MODES, load_settings
from RF_LSTM import features as fe

log = logging.getLogger("yyzj.service")

# 连续多少刀实测 MAE 高于基线就告警（不自动回滚，见 README 2.6）
REGRESS_RUN = 2

# 单步操作超过该毫秒数就按“慢操作”告警。现场反馈的偶发卡顿通常表现为
# 某一步（拉取/推理/写库）突然从几十毫秒涨到数秒甚至更长，先留痕再定位。
SLOW_MS = 1000.0


def _elapsed_ms(start: float) -> float:
    return (time.perf_counter() - start) * 1000.0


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
        # 每个算法一个条目：{algorithm: {"predictor", "meta", "version", "title"}}
        self.models: dict[str, dict] = {}
        # 主算法别名：app.py 的启动判空与 /status 的 model 字段直接读这两个属性
        self.model = None
        self.model_meta: dict | None = None
        self.model_lock = threading.Lock()
        self.ingest_lock = threading.Lock()
        # 接入（入库+评分+重新预测）与热加载后的重新预测互斥：否则热加载那一路可能带着旧的末刀
        # 读到“目标 = K”，而此时第 K 刀刚入库并评分完，它晚一步写入就把已评分的预测清掉、
        # 并让 latest_prediction 退回已过时的目标刀。RLock：ingest_cut 内部会调用 refresh_prediction
        self._predict_lock = threading.RLock()
        # 告警重启后仍可在快照里看到：只恢复已持久化的 level>=1 记录。
        try:
            recent_alerts = db.recent_alerts(50)
        except Exception:
            recent_alerts = []
        self.alerts: deque = deque(recent_alerts, maxlen=50)
        self.latest_prediction: dict | None = None
        self.last_event_id = db.last_event_id()
        self._backlog_on = False      # 积压告警只在越过阈值时发一次，避免每刀重复
        self._regress_run = 0
        self._pending_msgs: list = []  # 模型加载失败等需要推送的告警，由 poll_events 取走
        # 未加载的算法 → 原因（无版本 / 加载失败），供 missing 与 /status.algorithms 展示
        self.unavailable: dict[str, str] = {}
        # 加载失败的 (算法 → (版本, 原因))：同一版本不重复读权重、不重复告警
        self.failed: dict[str, tuple[str, str]] = {}
        # 文件缺失/校验失败的已告警状态：同一 (版本, 原因) 只告警、重新预测一次；
        # 单独记录，文件补回后下一轮就能正常加载，不被“同版本加载失败只试一次”挡住
        self._model_notified: dict[str, tuple[str, str]] = {}
        # 未来多刀预测曲面缓存：键为 (算法, base_cut, 版本, horizons)，避免每 30 秒重复递推；
        # 每个算法各留一条，用户来回切换算法时无需重新推理
        self._forecast_cache: dict[tuple, dict] = {}
        self._forecast_locks: dict[str, threading.Lock] = {}
        self._forecast_lock_guard = threading.Lock()

    # ---------- 设置 ----------
    def settings(self) -> dict:
        return load_settings(self.cfg, self.db)

    def primary_alg(self) -> str:
        """当前顶层预测/告警/评分使用的主算法。"""
        return primary_algorithm(self.cfg)

    def put_settings(self, values: dict) -> dict:
        """写入运行设置并返回合并后的完整设置；review_mode 只接受 hybrid / manual。"""
        if "review_mode" in values and values["review_mode"] not in REVIEW_MODES:
            raise ValueError(f"review_mode 只能是 {' / '.join(REVIEW_MODES)}")
        self.db.put_settings(values)
        return self.settings()

    # ---------- 模型 ----------
    def reload_model(self, force=False) -> bool:
        """遍历启用的算法，各自取 active 版本热加载；某个算法加载失败只禁用该算法。

        没有 active 版本的算法不加载任何兜底权重：必须先在目标环境训练出版本
        （trainer bootstrap/once）。
        """
        t_all = time.perf_counter()
        new: dict[str, dict] = {}
        changed = False
        for alg in enabled_algorithms(self.cfg):
            rec = self.models.get(alg)
            active = self.db.active_version(self.face, alg)
            if active is None:
                self.unavailable[alg] = "无可用模型，需先执行 trainer bootstrap"
                self.failed.pop(alg, None)
                continue
            if rec is not None and rec["version"] == active["version"] and not force:
                new[alg] = rec
                self.unavailable.pop(alg, None)
                continue
            # 版本记录存在但权重被清理/没随项目复制过来：直接给出可操作的提示，
            # 避免每轮加载都抛出 meta.json 的原始文件路径。
            if not core_bundle.available(self.cfg.models_dir, active["version"]):
                reason = f"模型文件缺失：{active['version']}（需重新训练该算法）"
                self.unavailable[alg] = reason
                # 该分支每轮（2 秒）都会走到：告警、日志与“重新预测”只在状态首次变化时做一次，
                # 否则会刷满 events 的 1000 条上限，并让其他算法每 2 秒重新推理
                if self._model_notified.get(alg) != (active["version"], reason):
                    self._model_notified[alg] = (active["version"], reason)
                    changed = True
                    log.warning("%s 的 active 版本 %s 模型文件缺失（%s）", title(alg), active["version"], reason)
                    self._pending_msgs.append(("alert", self._push_alert(
                        1, "model", f"【模型文件缺失】{title(alg)} {active['version']}，该算法已禁用；"
                                    f"请重新执行 trainer bootstrap --algorithm {alg}", persist=True)))
                continue
            ok, reason = core_bundle.validate(self.cfg.models_dir, active["version"], self.cfg, alg)
            if not ok:
                self.unavailable[alg] = reason
                if self._model_notified.get(alg) != (active["version"], reason):
                    self._model_notified[alg] = (active["version"], reason)
                    changed = True
                    log.warning("%s 的 active 版本 %s 校验失败（%s）", title(alg), active["version"], reason)
                    self._pending_msgs.append(("alert", self._push_alert(
                        1, "model", f"【模型校验失败】{title(alg)} {active['version']}：{reason}，该算法已禁用",
                        persist=True)))
                continue
            self._model_notified.pop(alg, None)
            # 同一版本的加载失败只重试一次，不每 2 秒重读权重、不重复告警
            failed = self.failed.get(alg)
            if not force and failed and failed[0] == active["version"]:
                self.unavailable[alg] = failed[1]
                continue
            t0 = time.perf_counter()
            try:
                predictor, meta = load_predictor(alg, self.cfg.models_dir, active["version"], self.db, self.cfg)
            except Exception as e:      # 单个算法坏掉不影响另一个
                changed = True
                reason = f"加载失败：{e}"
                self.failed[alg] = (active["version"], reason)
                self.unavailable[alg] = reason
                log.warning("加载算法 %s %s 失败（%.0f ms）：%s", title(alg), active["version"],
                            _elapsed_ms(t0), e)
                self._pending_msgs.append(("alert", self._push_alert(
                    1, "model", f"【模型加载失败】{title(alg)} {active['version']}：{e}，该算法已禁用",
                    persist=True)))
                continue
            log.info("加载算法 %s %s 完成，用时 %.0f ms", title(alg), active["version"], _elapsed_ms(t0))
            new[alg] = {"predictor": predictor, "meta": {**meta, "status": active["status"]},
                        "version": active["version"], "title": title(alg)}
            self.failed.pop(alg, None)
            self.unavailable.pop(alg, None)
            changed = True
        if set(new) != set(self.models):
            changed = True
        if not changed:
            return False
        with self.model_lock:
            self.models = new
            main = new.get(self.primary_alg()) or next(iter(new.values()), None)
            self.model = main["predictor"] if main else None
            self.model_meta = main["meta"] if main else None
        loaded = "，".join(f"{a} {r['version']}" for a, r in new.items()) or "无"
        if new:
            log.info("模型热加载完成（%.0f ms）：%s", _elapsed_ms(t_all), loaded)
        else:
            log.warning("模型热加载后没有可用算法（%.0f ms）", _elapsed_ms(t_all))
        return changed

    def _info(self, alg: str, rec: dict) -> dict:
        m = rec["meta"]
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
        return {"algorithm": alg, "title": rec["title"], "version": rec["version"], "enabled": True,
                "mode": m.get("mode"), "metrics": m.get("metrics"), "train_to_cut": train_to,
                "includes_sim": m.get("includes_sim"), "created_at": created,
                "age_hours": age_hours, "behind_cuts": behind_cuts}

    def model_info(self, algorithm: str | None = None) -> dict | None:
        """主算法（或指定算法）的版本信息；保留原字段名，前端顶栏与训练器都在用。"""
        if algorithm is None:
            algorithm = self.primary_alg()
        rec = self.models.get(algorithm)
        return self._info(algorithm, rec) if rec else None

    def algorithms_info(self) -> dict:
        """启用集合的算法状态；未加载的也列出，方便大屏提示“缺版本/缺数据”。"""
        out = {}
        for alg in enabled_algorithms(self.cfg):
            rec = self.models.get(alg)
            if rec is None:
                entry = {"algorithm": alg, "title": title(alg), "version": None,
                         "enabled": True, "loaded": False,
                         "metrics": None, "age_hours": None, "behind_cuts": None,
                         "reason": self.unavailable.get(alg)}
            else:
                entry = {**self._info(alg, rec), "loaded": True, "reason": None}
            out[alg] = entry
        return out

    def _require_model(self, algorithm: str | None = None):
        algorithm = algorithm or self.primary_alg()
        rec = self.models.get(algorithm)
        if rec is None:
            raise RuntimeError(f"{title(algorithm)} 未加载（缺少可用版本）")
        return rec["predictor"], rec["version"]

    # ---------- 预测 ----------
    def predict_from_db(self, algorithm: str | None = None, horizon: int = 1):
        """按算法预测下一刀；返回 (y[1,S], 最后一刀, 版本, lo|None, hi|None)。"""
        algorithm = algorithm or self.primary_alg()
        predictor, ver = self._require_model(algorithm)
        cuts = self.db.recent_cuts(self.face, 1)
        if not cuts:
            raise RuntimeError("历史数据不足")
        base_cut = cuts[-1]["cut_no"]
        t0 = time.perf_counter()
        values, lo, hi = predictor.predict_for_cut(base_cut)
        elapsed = _elapsed_ms(t0)
        if elapsed >= SLOW_MS:
            log.warning("接口预测 %s 基准 %s 刀耗时 %.0f ms", title(algorithm), base_cut, elapsed)
        else:
            log.info("接口预测 %s 基准 %s 刀完成，用时 %.0f ms", title(algorithm), base_cut, elapsed)
        y = np.asarray(values, dtype=float)[None, :]
        if y.shape[1] != int(self.cfg.face.n_supports):
            raise RuntimeError(f"{title(algorithm)} 返回 {y.shape[1]} 个支架，与配置不一致")
        return y, cuts[0], ver, lo, hi

    def predict_from_history(self, history: list[dict], algorithm: str | None = None,
                             horizon: int = 1) -> tuple[np.ndarray, str]:
        """history 入参推理；只有实现了 predict_history 的算法可用（当前 RF_LSTM、PB_HGB）。"""
        algorithm = algorithm or self.primary_alg()
        predictor, ver = self._require_model(algorithm)
        if not hasattr(predictor, "predict_history"):
            raise ValueError(f"{title(algorithm)} 不支持 history 入参，请使用库中历史数据")
        t0 = time.perf_counter()
        out = predictor.predict_history(history, horizon), ver
        elapsed = _elapsed_ms(t0)
        if elapsed >= SLOW_MS:
            log.warning("接口预测 %s（history %d 刀）耗时 %.0f ms", title(algorithm), len(history), elapsed)
        else:
            log.info("接口预测 %s（history %d 刀）完成，用时 %.0f ms", title(algorithm), len(history), elapsed)
        return out

    def target_cut_for(self, base_cut: int, numbering: dict | None = None) -> int:
        """基于库内末刀 base_cut 的预测目标刀号：取 max(末刀 + 1, 编号状态的下一刀)。

        大屏推送、曲面预测和 POST /predict 都走这里，保证同一时刻三处的目标刀号一致。
        编号状态只在标定/历史导入时更新，正常采集期间落后于末刀，所以要取较大值。
        """
        if numbering is None:
            numbering = self.db.get_numbering(self.face)
        nxt = numbering.get("next_cut_no")
        return max(int(base_cut) + 1, int(nxt)) if nxt is not None else int(base_cut) + 1

    def refresh_prediction(self) -> list:
        with self._predict_lock:
            return self._refresh_prediction()

    def _refresh_prediction(self) -> list:
        """对每个已加载算法各预测一次下一刀，缓存并返回推送消息。

        顶层 model_version / values 取主算法那一条（不是 series[0]，避免遍历顺序变化时静默改口径）。
        某个算法预测失败时只把该曲线置空，不阻塞其他算法。
        """
        t_all = time.perf_counter()
        last_cuts = self.db.recent_cuts(self.face, 1)
        if not last_cuts:
            return []
        last = last_cuts[0]
        # 目标刀取编号状态的“下一刀”（做过刀号标定后 = 标定的下一刀）。
        # 库里的编号水位只在标定/历史导入时更新，正常采集期间会落后于库内末刀，
        # 所以取 max(库内末刀 + 1, 编号状态)：标定跳号时编号领先，否则退回末刀 + 1。
        numbering = self.db.get_numbering(self.face)
        db_next = numbering.get("next_cut_no")
        base_cut = int(last["cut_no"])
        target = self.target_cut_for(base_cut, numbering)
        # 缺口刀数：标定跳号时 base 与 target 之间没有实测数据的刀数；没有缺口时为 0
        gap_cuts = max(0, int(target) - base_cut - 1)
        # 启用但没有加载的算法（无版本/加载失败）也要在 missing 里给出原因
        missing = {alg: self.unavailable[alg] for alg in enabled_algorithms(self.cfg)
                   if alg not in self.models and alg in self.unavailable}
        series = []
        timings: list[str] = []
        for alg, rec in self.models.items():
            t0 = time.perf_counter()
            try:
                values, lo, hi = rec["predictor"].predict_for_cut(last["cut_no"])
            except Exception as e:          # 单个算法出错不影响另一个
                missing[alg] = f"预测失败：{e}"
                log.warning("算法 %s %s 预测第 %s 刀失败（%.0f ms）：%s", rec["title"], rec["version"],
                            target, _elapsed_ms(t0), e)
                continue
            predict_ms = _elapsed_ms(t0)
            values = np.asarray(values, dtype=float)
            if values.shape[0] != int(self.cfg.face.n_supports):
                missing[alg] = f"返回 {values.shape[0]} 个支架，与配置不一致"
                log.warning("算法 %s %s 预测第 %s 刀返回 %d 个支架，与配置 %d 不一致",
                            rec["title"], rec["version"], target, values.shape[0], int(self.cfg.face.n_supports))
                continue
            t1 = time.perf_counter()
            self.db.save_prediction(self.face, target, last["cut_no"], rec["version"], values, algorithm=alg)
            save_ms = _elapsed_ms(t1)
            timings.append(f"{alg} {predict_ms:.0f}ms" + (f"/存 {save_ms:.0f}ms" if save_ms >= 100 else ""))
            if predict_ms >= SLOW_MS or save_ms >= SLOW_MS:
                log.warning("算法 %s %s 预测第 %s 刀耗时 %.0f ms，写库 %.0f ms",
                            rec["title"], rec["version"], target, predict_ms, save_ms)
            series.append({
                "algorithm": alg, "title": rec["title"], "version": rec["version"],
                "values": to_json_values(values),
                "lo": None if lo is None else to_json_values(lo),
                "hi": None if hi is None else to_json_values(hi),
            })
        # 顶层只认主算法：主算法没产出时留空，绝不拿 series[0] 顶替
        primary = next((s for s in series if s["algorithm"] == self.primary_alg()), None)
        # 目标刀距离：编号状态与目标一致时用标定算好的下一刀距离（跨缺口）；
        # 否则按“库内末刀 + 一步推进”。
        if (db_next is not None and int(db_next) == int(target)
                and numbering.get("next_distance_m") is not None):
            target_distance = round(float(numbering["next_distance_m"]), 3)
        else:
            target_distance = round((last["distance_m"] or 0) + self.cfg.face.step_m, 3)
        self.latest_prediction = {
            "model_version": primary["version"] if primary else None,
            "base_cut": base_cut, "target_cut": int(target),
            "gap_cuts": gap_cuts,
            "target_distance_m": target_distance,
            "values": primary["values"] if primary else [],
            "series": series, "missing": missing,
            "primary_missing": primary is None,
            "created_at": now(),
        }
        def _log_done():
            total_ms = _elapsed_ms(t_all)
            if series:
                log.info("第 %s 刀预测完成（%d 个算法：%s），合计 %.0f ms",
                         target, len(series), "，".join(timings), total_ms)
            elif missing:
                log.warning("第 %s 刀预测无产出（%.0f ms）：%s", target, total_ms,
                            "；".join(f"{a}: {r}" for a, r in missing.items()))

        if not series:
            _log_done()
            # 没有曲线也推一次：前端据此清空面板并展示 missing 原因
            return [("prediction", self.latest_prediction)] if missing else []
        msgs = [("prediction", self.latest_prediction)]
        if primary is None:
            _log_done()
            # 主算法没产出：series 里只有其他算法，顶层留空，也不产生超阈值告警
            return msgs
        s = self.settings()
        vals = np.array([np.nan if v is None else v for v in primary["values"]], dtype=float)
        hi = [(i + 1, v) for i, v in enumerate(vals) if v >= s["danger_mpa"]]
        if hi:      # 超阈值告警只按主算法产生，文案带算法名
            msgs += self._alert(1, "prediction", f"【压力预测·{primary['title']}】第 {target} 刀预计 "
                                f"{len(hi)} 个支架超过危险阈值 {s['danger_mpa']} MPa（{self._fmt(hi)}）")
        _log_done()
        return msgs

    # ---------- 告警 ----------
    @staticmethod
    def _fmt(items, k=4):
        top = sorted(items, key=lambda x: -x[1])[:k]
        s = "、".join(f"#{i} {v:.1f}" for i, v in top)
        return s + (" 等" if len(items) > k else "")

    def _push_alert(self, level, source, msg, persist: bool = False) -> dict:
        a = {"time": now()[11:], "level": level, "source": source, "msg": msg}
        self.alerts.appendleft(a)
        if persist and int(level) >= 1:
            # 只持久化需要跨重启保留的告警；level 0 的提示继续只放内存。
            # 不推进 last_event_id：让 poll_events 自己读到并跳过这条 alert，
            # 避免把期间训练器写入的、id 更小的事件一起跳过。
            self.db.add_event("alert", a)
        return a

    def _alert(self, level, source, msg) -> list:
        a = self._push_alert(level, source, msg, persist=int(level) >= 1)
        # level>=1 已写入 events；poll_events 会跳过自己写的 alert，避免重复推送。
        return [("alert", a)]

    # ---------- 接入 ----------
    def _status_for(self, qc, mode, cut_no) -> tuple[str, str | None]:
        """hybrid 风险升级：质检拦截/人工/剔除占比/抽样；回归与偏差在评分后回写。"""
        return _review_status(self.cfg, qc, mode, cut_no)

    def ingest_cut(self, cut: dict, source_tag: str) -> list:
        """处理新到的一刀，返回推送消息。重复刀号忽略。"""
        with self._predict_lock:
            return self._ingest_cut(cut, source_tag)

    def _ingest_cut(self, cut: dict, source_tag: str) -> list:
        t_all = time.perf_counter()
        cut_no = cut["cut_no"]
        t0 = time.perf_counter()
        s = self.settings()
        prev = self.db.prev_cuts(self.face, cut_no, 5)
        qc = check_cut(cut["values"], prev, cut, self.cfg)
        status, review_reason = self._status_for(qc, s["review_mode"], cut_no)
        qc["review_reason"] = review_reason
        # 只读口径：同一刀在不同算法里的有效/无效支架不同，写进 qc 便于审计。
        qc["algorithm_validity"] = {
            alg: validity_report(cut["values"], alg) for alg in enabled_algorithms(self.cfg)
        }
        log.debug("第 %s 刀分算法有效支架：%s", cut_no, "；".join(
            f"{alg} {v['valid']}/{v['total']}" for alg, v in qc["algorithm_validity"].items()))
        excluded = qc["excluded"] if status != "rejected" else []
        qc_ms = _elapsed_ms(t0)
        t0 = time.perf_counter()
        inserted = self.db.insert_cut(self.face, cut_no, cut["distance_m"], cut["cut_time"], cut["values"],
                                      source_tag, status, qc, excluded,
                                      time_source=cut.get("time_source"))
        insert_ms = _elapsed_ms(t0)
        if not inserted:
            existing = self.db.get_cut(self.face, cut_no)
            if existing is None or str(existing.get("cut_time") or "") == str(cut.get("cut_time") or ""):
                log.info("第 %s 刀已存在，忽略重复接入（来源 %s，判定 %.0f ms）", cut_no, source_tag, qc_ms)
                return []
            # 同号不同刀：识别器刀号落后于库内（state 重置/丢失等），新实测会被丢掉，必须让现场看到
            msg = (f"【刀号冲突】第 {cut_no} 刀与库内已有刀同号（库内 {existing.get('cut_time')}，"
                   f"新到 {cut.get('cut_time')}），新数据未入库，请在刀号标定中检查编号")
            log.warning("face=%s %s（来源 %s）", self.face, msg, source_tag)
            return self._alert(2, "ingest", msg)
        msgs = [("reading", {**cut, "status": status, "source": source_tag, "qc": qc,
                             "excluded": excluded})]

        # 评分：本刀实测 vs 之前对本刀的各算法预测，以及沿用上一刀基线
        t0 = time.perf_counter()
        preds = self.db.get_predictions(self.face, cut_no)
        escalate_reason = None
        dev_hit = 0
        if preds and prev:
            real = data.clean(np.array([np.nan if v is None else v for v in cut["values"]]), self.cfg)
            last_row, _, _ = data.matrix_from_cuts(prev[-1:], self.cfg, training=False)
            base = metrics(real, last_row[0])
            scored: dict[str, dict] = {}
            for alg, pred in preds.items():
                base_of_pred = pred.get("base_cut")
                if base_of_pred is not None and int(base_of_pred) != int(cut_no) - 1:
                    # 跳号标定后的预测：基准是缺口之前的末刀，数值是单步预测，目标刀却在缺口之后。
                    # 拿它和实测算 MAE/偏差会把“缺口里压力的自然变化”算成模型误差，
                    # 污染实时 MAE 趋势并误触发回归/偏差升级；只展示，不评分。
                    log.info("第 %s 刀的 %s 预测基于第 %s 刀（跨缺口），不参与评分与风险升级",
                             cut_no, alg, base_of_pred)
                    continue
                p = np.array([np.nan if v is None else v for v in pred["values"]], dtype=float)
                m = metrics(real, p)
                if m["mae"] is None:
                    continue
                self.db.score_prediction(self.face, cut["cut_no"], m["mae"], base["mae"], algorithm=alg)
                scored[alg] = {"mae": m["mae"], "baseline_mae": base["mae"],
                               "model_version": pred["model_version"], "values": p}
            main_alg = self.primary_alg() if self.primary_alg() in scored else (
                next(iter(scored)) if scored else None)
            if main_alg:
                main = scored[main_alg]
                live = self.db.live_mae(self.face, algorithm=main_alg)
                msgs.append(("evaluation", {
                    "cut_no": cut["cut_no"], "algorithm": main_alg,
                    "model_version": main["model_version"], "mae": main["mae"],
                    "baseline_mae": main["baseline_mae"], "live": live,
                    "by_algorithm": {a: {"mae": v["mae"], "baseline_mae": v["baseline_mae"],
                                         "model_version": v["model_version"]} for a, v in scored.items()},
                }))
                # 回归升级与偏差升级只按主算法判定，避免两条曲线的噪声叠加成待审原因
                msgs += self._check_regression(main["mae"], main["baseline_mae"], cut["cut_no"])
                r = self.cfg.review
                if r.escalate_on_regression and self._regress_run >= REGRESS_RUN:
                    escalate_reason = "regression"
                elif r.dev_supports > 0 and r.dev_mpa > 0:
                    valid = np.isfinite(real) & np.isfinite(main["values"])
                    dev_hit = int(np.sum(valid & (np.abs(real - main["values"]) >= r.dev_mpa)))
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

        score_ms = _elapsed_ms(t0)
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
            msgs.append(("review_pending", self.pending_info(cut_no)))
            msgs += self._check_backlog()
        t0 = time.perf_counter()
        msgs += self.refresh_prediction()
        predict_ms = _elapsed_ms(t0)
        total_ms = _elapsed_ms(t_all)
        log.info("第 %s 刀处理完成（%s / %s）：质检 %.0f ms，入库 %.0f ms，评分 %.0f ms，"
                 "预测 %.0f ms，合计 %.0f ms，推送 %d 条",
                 cut_no, source_tag, status, qc_ms, insert_ms, score_ms, predict_ms, total_ms, len(msgs))
        if total_ms >= SLOW_MS:
            log.warning("第 %s 刀处理偏慢（%.0f ms）：质检 %.0f ms，入库 %.0f ms，评分 %.0f ms，预测 %.0f ms",
                        cut_no, total_ms, qc_ms, insert_ms, score_ms, predict_ms)
        return msgs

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
            t_all = time.perf_counter()
            after = self.db.max_cut(self.face)
            t0 = time.perf_counter()
            cuts = self.source.fetch(after)
            fetch_ms = _elapsed_ms(t0)
            if not cuts:
                # 正常情况下一次拉取只有几毫秒；突然出现秒级耗时才值得记录
                if fetch_ms >= SLOW_MS:
                    log.warning("数据源拉取耗时 %.0f ms，本轮无新数据（本地最大刀号 %s）", fetch_ms, after)
                else:
                    log.debug("数据源拉取 %.0f ms，无新数据（本地最大刀号 %s）", fetch_ms, after)
                return []
            nums = [c["cut_no"] for c in cuts]
            log.info("数据源拉取到 %d 刀（%s..%s，本地水位线 %s），拉取用时 %.0f ms%s",
                     len(cuts), nums[0], nums[-1], after, fetch_ms,
                     "（明显偏慢，检查对方库连接/网络）" if fetch_ms >= SLOW_MS else "")
            msgs = []
            for i, cut in enumerate(cuts, 1):
                t0 = time.perf_counter()
                got = self.ingest_cut(cut, self.source.tag)
                msgs += got
                if len(cuts) > 1:
                    # 积压补数时逐刀记录，便于确认“先卡住、再连续推送”是否由批量补数引起
                    log.info("本轮第 %d/%d 刀（第 %s 刀）处理完成，用时 %.0f ms，产出 %d 条推送",
                             i, len(cuts), cut["cut_no"], _elapsed_ms(t0), len(got))
            total_ms = _elapsed_ms(t_all)
            log.info("本轮接入完成：%d 刀，共 %d 条推送，总用时 %.0f ms（拉取 %.0f ms）",
                     len(cuts), len(msgs), total_ms, fetch_ms)
            if total_ms >= SLOW_MS:
                log.warning("本轮接入偏慢：%d 刀共 %.0f ms，平均 %.0f ms/刀",
                            len(cuts), total_ms, total_ms / max(1, len(cuts)))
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
        t_all = time.perf_counter()
        msgs, self._pending_msgs = self._pending_msgs, []
        for e in self.db.events_after(self.last_event_id):
            self.last_event_id = e["id"]
            if e["type"] in ("model_updated", "alert"):   # alert 由本进程自己推送过
                continue
            msgs.append((e["type"], e["data"]))
        # 以 active 版本为准热加载（训练器上线、大屏回滚、purge-sim 都会改变它）
        reload_ms = 0.0
        if self.reload_model():
            t0 = time.perf_counter()
            msgs.append(("model_updated", self.model_info()))
            msgs.append(("algorithms_updated", self.algorithms_info()))
            msgs += self.refresh_prediction()
            reload_ms = _elapsed_ms(t0)
        total_ms = _elapsed_ms(t_all)
        if total_ms >= SLOW_MS:
            log.warning("事件轮询偏慢：合计 %.0f ms（热加载 %s，事件 %d 条）",
                        total_ms, "已触发" if reload_ms else "未触发", len(msgs))
        elif reload_ms:
            log.info("训练器事件处理完成：热加载与重预测 %.0f ms，合计 %.0f ms", reload_ms, total_ms)
        return msgs

    # ---------- 状态 ----------
    def surface_forecast(self, algorithm: str | None = None,
                         horizons: tuple[int, ...] = tuple(range(1, 31))) -> dict:
        """工作面压力分布的未来预测；按 algorithm 选择 RF_LSTM / LightGBM / PINN。

        默认返回未来 1–30 刀的连续递推，包含 10/20/30 刀：预测曲面必须从当前
        推进位置紧接实测末端，只给 10/20/30 三条会留下 9 刀的空档。

        刀号口径（大屏整改后）：模型递推仍以库内末刀为基准（predict_horizons），
        但刀号从“标定后的下一刀”（编号状态的 next_cut_no，与 refresh_prediction
        的目标刀一致）开始：第 h 刀对应 K + h。第 1 刀的数值直接取 refresh_prediction
        的同一份（latest_prediction），保证 3D 第 1 刀与预测面板完全一致；第 2–30 刀
        从它往后递推。跳号标定后，3D 曲面同样从标定的下一刀开始，不冒充连续推进。
        """
        algorithm = algorithm or self.primary_alg()
        latest = self.db.recent_cuts(self.face, 1)
        if not latest:
            return {"algorithm": algorithm, "items": [], "reason": "暂无数据"}
        if algorithm not in ALGORITHMS:
            return {"algorithm": algorithm, "items": [], "reason": f"未注册的算法：{algorithm}"}
        base = latest[0]
        rec = self.models.get(algorithm)
        if rec is None:
            reason = self.unavailable.get(algorithm) or f"{title(algorithm)} 未加载（缺少可用版本）"
            return {"algorithm": algorithm, "items": [], "reason": reason}
        version = rec["version"]
        numbering = self.db.get_numbering(self.face)
        db_next = numbering.get("next_cut_no")
        # 目标刀（= 当前刀 K + 1），与 refresh_prediction、POST /predict 同一口径
        target = self.target_cut_for(int(base["cut_no"]), numbering)
        key = (algorithm, int(base["cut_no"]), int(target), version, tuple(horizons))
        cached = self._forecast_cache.get(key)
        if cached is not None:
            log.debug("曲面预测命中缓存：%s 第 %s 刀 %d 个 horizon", algorithm, base["cut_no"], len(horizons))
            return cached
        # 同一算法的并发请求（定时刷新 + 前端预取/切换）只递推一次；不同算法互不阻塞
        t_wait = time.perf_counter()
        with self._forecast_lock(algorithm):
            cached = self._forecast_cache.get(key)
            if cached is not None:
                log.debug("曲面预测等待同算法递推后命中缓存：%s 第 %s 刀（等待 %.0f ms）",
                          algorithm, base["cut_no"], _elapsed_ms(t_wait))
                return cached
            if _elapsed_ms(t_wait) >= SLOW_MS:
                log.warning("曲面预测 %s 等待同算法锁 %.0f ms", algorithm, _elapsed_ms(t_wait))
            t0 = time.perf_counter()
            try:
                ys = rec["predictor"].predict_horizons(base["cut_no"], max(horizons))
            except Exception as e:          # 多步预测失败只影响预测曲面，不影响下一刀预测
                log.warning("曲面预测 %s 第 %s 刀失败（%.0f ms）：%s", algorithm, base["cut_no"],
                            _elapsed_ms(t0), e)
                return {"algorithm": algorithm, "version": version, "items": [],
                        "reason": f"预测失败：{e}"}
            predict_ms = _elapsed_ms(t0)
            if predict_ms >= SLOW_MS:
                log.warning("曲面预测 %s 递推 %d 刀耗时 %.0f ms（期间占用推理线程）",
                            algorithm, max(horizons), predict_ms)
            else:
                log.info("曲面预测 %s：基准 %s 刀，递推 %d 刀，用时 %.0f ms",
                         algorithm, base["cut_no"], max(horizons), predict_ms)
            step = float(self.cfg.face.step_m)
            base_distance = float(base["distance_m"] or 0)
            # 第 1 刀的数值：优先用 refresh_prediction 的同一份（与预测面板完全一致）；
            # latest_prediction 陈旧（基准/目标对不上）时退回递推结果。
            first_values = ys[0]
            lp = self.latest_prediction
            if (isinstance(lp, dict) and int(lp.get("base_cut") or 0) == int(base["cut_no"])
                    and int(lp.get("target_cut") or 0) == int(target)):
                s = next((x for x in (lp.get("series") or [])
                          if x.get("algorithm") == algorithm), None)
                if s is not None and s.get("values"):
                    first_values = s["values"]
            # 第 1 刀（= 标定的下一刀）的推进距离：编号状态与目标一致时用标定距离；
            # 否则按“库内末刀 + 一步推进”。
            if (db_next is not None and int(db_next) == int(target)
                    and numbering.get("next_distance_m") is not None):
                first_distance = float(numbering["next_distance_m"])
            else:
                first_distance = base_distance + step
            items = []
            for h in horizons:
                values = first_values if int(h) == 1 else ys[int(h) - 1]
                items.append({
                    "horizon": int(h),
                    # 第 h 刀对应 K + h：跳号标定后刀号如实从 K+1 起算
                    "cut_no": int(target) + int(h) - 1,
                    "distance_m": round(first_distance + step * (int(h) - 1), 3),
                    "values": to_json_values(values),
                })
            out = {
                "algorithm": algorithm,
                "title": title(algorithm),
                "version": version,
                "base_cut": base["cut_no"],
                "base_distance_m": base["distance_m"],
                "items": items,
            }
            # 新刀 / 新版本后旧基准刀的预测已无意义，只保留当前基准刀与目标的缓存
            self._forecast_cache = {
                k: v for k, v in self._forecast_cache.items()
                if k[1] == key[1] and k[2] == key[2]
            }
            self._forecast_cache[key] = out
            return out

    def _forecast_lock(self, algorithm: str) -> threading.Lock:
        """每个算法一把锁：预取与用户切换撞车时只算一次，不重复占用模型推理。"""
        with self._forecast_lock_guard:
            return self._forecast_locks.setdefault(algorithm, threading.Lock())

    def numbering_info(self) -> dict:
        """当前编号概况（下一刀编号/距离、库内末刀）；大屏和接口共用。"""
        state = self.db.get_numbering(self.face)
        latest = self.db.recent_cuts(self.face, 1)
        max_cut = int(latest[0]["cut_no"]) if latest else 0
        return {
            "next_cut_no": state.get("next_cut_no"),
            "next_distance_m": state.get("next_distance_m"),
            "max_cut": max_cut,
        }

    def status(self) -> dict:
        latest = self.db.recent_cuts(self.face, 1)
        # 支架数以实际数据长度为准；无数据时才退回配置值
        n_supports = len(latest[0]["values"]) if latest else int(self.cfg.face.n_supports)
        return {
            "face_id": self.face,
            "n_supports": n_supports,
            "latest_cut": ({k: latest[0][k] for k in ("cut_no", "distance_m", "cut_time", "status", "source")}
                           if latest else None),
            "numbering": self.numbering_info(),
            "model": self.model_info(),
            "algorithms": self.algorithms_info(),
            "live_mae": self.db.live_mae(self.face),
            **self.pending_info(),
            "source": self.source.tag if self.source else None,
            "settings": self.settings(),
        }
