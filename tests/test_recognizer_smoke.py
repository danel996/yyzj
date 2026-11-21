# -*- coding: utf-8 -*-
"""识别器冒烟：判刀函数必须真的能执行。

2026-11-21 现场事故：`recognizers/40108-20261108/detector.py` 少导入 `nanarr`，
插件导入正常、预热正常，但每个判断周期一进 `_decision` 就抛 NameError，被采集
循环当成 OPC 故障断开重连，14 小时没出一条候选刀。这些用例把“判刀真跑一遍”
钉在测试里，并确认冒烟能抓住同类问题。
"""
from __future__ import annotations

import importlib

import pytest

from yyzj.ingest.recognizer import plugins, smoke


@pytest.mark.parametrize("rec_id", sorted(plugins.scan()))
def test_every_loaded_recognizer_smoke_passes(rec_id):
    """所有已加载的识别器都能构造服务、喂数据、跑完判刀并落盘 state。"""
    info = smoke.run(plugins.get(rec_id))
    assert info["id"] == rec_id
    assert info["warmup_ready"] is True


def test_40108_decision_actually_runs_after_warmup():
    """预热完成后必须留下真正的判刀记录（不是只有“预热中”）。"""
    info = smoke.run(plugins.get("40108-20261108"))
    assert info["warmup"] is True
    assert info["decisions"] > 0


def test_smoke_catches_undefined_name_in_decision(monkeypatch):
    """把 nanarr 从模块里拿掉：冒烟必须报“判刀异常”，不能静默通过。"""
    module = importlib.import_module("recognizers.40108-20261108.detector")
    monkeypatch.delattr(module, "nanarr")
    with pytest.raises(RuntimeError, match="判刀异常"):
        smoke.run(plugins.get("40108-20261108"))
