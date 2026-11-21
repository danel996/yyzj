# -*- coding: utf-8 -*-
"""识别器冒烟：按插件目录构造识别服务、喂一段合成分钟数据，把判刀路径真跑一遍。

为什么要有：识别器插件能导入、能加载模型、能预热，都不代表判刀函数跑得起来。
2026-11-21 现场事故就是 ``recognizers/40108-20261108/detector.py`` 少导入一个
``nanarr``：插件加载正常，预热也正常，但每个判断周期一进 ``_decision`` 就抛
NameError，被采集循环当成“OPC 采集失败”断开重连，14 小时没出一条候选刀，
界面上只看到网络类报错。单元测试里 ``_decision`` 常被打桩，只有真喂数据才能
发现这类问题，所以把冒烟放在 ``run.py check`` 和 ``tests/test_recognizer_smoke.py``。

喂的是合成压力（不是现场数据）：只验证“判刀代码能执行”，不评估判得准不准；
判刀准确性由各识别器自己的 train/eval 脚本负责。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from yyzj.core.recognizer_spec import MODEL_FILE
from yyzj.ingest.recognizer import plugins

# 合成数据的支架数与分钟数：24 架足够覆盖分区特征；220 分钟 ≈ 40 个判断周期，
# 保证预热（36 个周期）之后还有几个周期真的执行判刀。
SMOKE_SUPPORTS = 24
SMOKE_MINUTES = 220
SMOKE_STEP_M = 1.0


def _config(supports: int = SMOKE_SUPPORTS) -> SimpleNamespace:
    """识别器 create_service 需要的最小配置（与 Config 的可读字段一致）。"""
    face = SimpleNamespace(id="smoke", n_supports=int(supports), step_m=SMOKE_STEP_M)
    recognizer = SimpleNamespace(
        start_cut=1, base_distance_m=0.0, decision_minutes=5,
        maintenance_start_hour=0, maintenance_end_hour=0,
        pressure_min=0.0, pressure_max=85.0, fill_value=30.0,
        threshold=None, min_gap_bins=None, valid_ratio_min=None)
    return SimpleNamespace(face=face, recognizer=recognizer)


def synth_frame(*, supports: int = SMOKE_SUPPORTS, minutes: int = SMOKE_MINUTES,
                start: datetime | None = None) -> pd.DataFrame:
    """合成一段“低压带沿工作面移动”的分钟数据：能让卸载特征、方向特征都动起来。"""
    start = start or datetime(2026, 11, 10, 8, 0, 0)
    rows = []
    for m in range(int(minutes)):
        stamp = (start + timedelta(minutes=m)).strftime("%Y-%m-%d %H:%M:%S")
        front = (m // 3) % max(1, int(supports))      # 每 3 分钟推进一段：模拟移架轨迹
        for index in range(1, int(supports) + 1):
            unloaded = 0 <= (index - front) % max(1, int(supports)) <= 2
            left = 3.0 if unloaded else 30.0 + (index % 7)
            right = 3.0 if unloaded else 28.0 + (index % 5)
            rows.append({"采集时间": stamp, "轮次": m + 1, "支架编号": index,
                         "左前立柱压力": left, "右前立柱压力": right,
                         "源时间": None, "异常": ""})
    return pd.DataFrame(rows)


def run(spec, *, supports: int = SMOKE_SUPPORTS, minutes: int = SMOKE_MINUTES) -> dict:
    """冒烟一个识别器；失败抛 RuntimeError（含具体原因），成功返回概况。"""
    plugin = spec.load_plugin()
    model_path = plugins.recognizer_dir(spec.id) / MODEL_FILE if spec.has_model else None
    if model_path is not None and not Path(model_path).is_file():
        raise RuntimeError(f"识别器目录缺少 {MODEL_FILE}")
    with tempfile.TemporaryDirectory(prefix="recognizer-smoke-") as temp:
        state_file = Path(temp) / "state.json"
        service = plugin.create_service(_config(supports), model_path=model_path,
                                        state_file=state_file, maintenance_enabled=False)
        # 判刀路径一抛异常就会冒到这里（平台层会在采集循环里兜住，冒烟要它冒出来）
        service.ingest(synth_frame(supports=supports, minutes=minutes))
        error = None
        status_fn = getattr(service, "decision_error_status", None)
        if callable(status_fn):
            error = status_fn()
        if error:
            raise RuntimeError(f"判刀异常：{error.get('message')}（{error.get('at')}）")
        decisions = list(service.st.get("decisions") or [])
        if getattr(service, "uses_warmup", False):
            warm = service.warmup_status() or {}
            if not warm.get("ready"):
                raise RuntimeError(f"预热没有完成：{warm}")
            # 预热完成后必须至少有一次真正的判刀记录，否则等于判刀没跑过
            judging = [d for d in decisions
                       if not str(d.get("状态") or "").startswith("历史窗口预热中")]
            if not judging:
                raise RuntimeError("判刀路径一次都没有执行（只有预热记录）")
        if not state_file.is_file():
            raise RuntimeError("判刀后 state 没有落盘")
        return {"id": spec.id, "title": spec.title, "decisions": len(decisions),
                "events": service.event_count(),
                "warmup": bool(getattr(service, "uses_warmup", False)),
                "warmup_ready": (service.warmup_status() or {}).get("ready")
                if getattr(service, "uses_warmup", False) else True}


def check_all() -> tuple[list[dict], dict[str, str]]:
    """冒烟所有已加载的识别器；返回 (成功概况, {识别器: 失败原因})。"""
    ok: list[dict] = []
    failed: dict[str, str] = {}
    for rec_id, spec in plugins.scan().items():
        try:
            ok.append(run(spec))
        except Exception as exc:                     # 单个识别器坏了不能拖垮自检
            failed[rec_id] = f"{type(exc).__name__}: {exc}"
    return ok, failed
