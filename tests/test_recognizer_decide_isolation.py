# -*- coding: utf-8 -*-
"""识别器判刀异常只影响本周期：编号、落盘与采集链都不能被打断。

对应 2026-11-21 现场事故：40108 插件少导入 `nanarr`，判刀每个周期抛 NameError，
异常冒到采集循环被当成“OPC 采集失败”断开重连，14 小时没出刀且界面只显示网络报错。
平台层现在兜住识别器异常，并把可读状态留在 state 里给界面看。
"""
from __future__ import annotations

import pandas as pd
import pytest

from yyzj.ingest.recognizer import tracker as tr


class _Boom(tr.CutTracker):
    """判刀永远抛异常：模拟插件里的 NameError/模型特征不一致这类代码问题。"""

    uses_warmup = False

    def _decision(self, rec):
        raise NameError("name 'nanarr' is not defined")


class _Ok(tr.CutTracker):
    uses_warmup = False

    def _decision(self, rec):
        return None


def _frame(minutes: int, supports: int = 2, start_minute: int = 0) -> pd.DataFrame:
    rows = []
    for m in range(start_minute, start_minute + minutes):
        stamp = f"2026-11-10 08:{m:02d}:00"
        for index in range(1, supports + 1):
            rows.append({"采集时间": stamp, "轮次": m + 1, "支架编号": index,
                         "左前立柱压力": 30.0 + index, "右前立柱压力": 28.0 + index,
                         "源时间": None, "异常": ""})
    return pd.DataFrame(rows)


def test_decision_error_does_not_break_ingest_or_state(tmp_path):
    path = tmp_path / "state.json"
    svc = _Boom(path, supports=2, advance=1.0, decision_minutes=5, maintenance_enabled=False)
    svc.ingest(_frame(11))                       # 不抛异常：采集链继续
    assert path.is_file()                        # state 照常落盘
    status = svc.decision_error_status()
    assert status["message"].startswith("NameError")
    assert status["at"] == "2026-11-10 08:10:00"
    # 判断记录里留下可读状态，界面上能解释“为什么没出刀”
    assert any("判刀异常" in str(d.get("状态")) for d in svc.st["decisions"])
    # 编号没有被弄乱
    assert svc.numbering_snapshot()["next_cut_no"] == 1


def test_decision_error_clears_after_recovery(tmp_path):
    svc = _Boom(tmp_path / "state.json", supports=2, advance=1.0,
                decision_minutes=5, maintenance_enabled=False)
    svc.ingest(_frame(6))
    assert svc.decision_error_status() is not None

    svc._decision = lambda rec: None              # 插件修好了（或换了一个识别器）
    svc.ingest(_frame(5, start_minute=6))
    assert svc.decision_error_status() is None


def test_no_decision_error_by_default(tmp_path):
    svc = _Ok(tmp_path / "state.json", supports=2, advance=1.0,
              decision_minutes=5, maintenance_enabled=False)
    svc.ingest(_frame(11))
    assert svc.decision_error_status() is None


def test_anchor_and_numbering_survive_decision_errors(tmp_path):
    """标定过的下一刀编号不能因为判刀异常被重置。"""
    svc = _Boom(tmp_path / "state.json", supports=2, advance=1.0,
                decision_minutes=5, maintenance_enabled=False)
    svc.set_anchor(1258, 1258.0)
    svc.ingest(_frame(11))
    assert svc.numbering_snapshot()["next_cut_no"] == 1258
    with pytest.raises(ValueError):
        # 时钟跳变这类“数据/state 问题”仍然抛错，交给人工重置，不被兜底掩盖
        svc._finish_minute(dict(t="2030-01-01 10:00:00", l=[30.0, 30.0], r=[30.0, 30.0],
                                received_supports=2, source_time=None))
