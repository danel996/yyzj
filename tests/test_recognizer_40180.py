"""40180 逐刀快照识别器：正常变化计刀，整帧低压停机帧忽略。"""
from __future__ import annotations

import pandas as pd
import pytest

from tests._util import load_test_config
from yyzj.ingest.recognizer import plugins

RECOGNIZER = "40180-20261121"
A = [20.0, 21.0, 22.0, 23.0]
B = [30.0, 31.0, 32.0, 33.0]
LOW = [2.5, 2.5, 2.0, 3.0]


def _frame(values, t="2026-11-18 10:00:00", source_times=None):
    stamps = source_times or ["2026-11-18 09:59:58"] * len(values)
    return pd.DataFrame([
        {"采集时间": t, "轮次": 1, "支架编号": i + 1, "左前立柱压力": v,
         "右前立柱压力": v, "异常": "", "源时间": stamps[i]}
        for i, v in enumerate(values)])


def _service(tmp_path, n=4):
    cfg = load_test_config(tmp_path, n_supports=n, recognizer_id=RECOGNIZER)
    cfg.recognizer.maintenance_start_hour = 0
    cfg.recognizer.maintenance_end_hour = 0
    return cfg, plugins.get(RECOGNIZER).load_plugin().create_service(
        cfg, model_path=None, state_file=cfg.path(cfg.recognizer.state))


def test_40180_plugin_is_scanned_and_not_trainable():
    specs = plugins.scan()
    assert RECOGNIZER in specs
    assert specs[RECOGNIZER].trainable is False
    assert specs[RECOGNIZER].has_model is False


def test_low_pressure_frame_is_ignored_and_does_not_replace_snapshot(tmp_path):
    _, svc = _service(tmp_path)
    svc.ingest(_frame(A, "2026-11-18 10:00:01"))
    assert [e["相对刀数"] for e in svc.take_new_events()] == [1]

    svc.ingest(_frame(LOW, "2026-11-18 10:00:05"))
    assert svc.take_new_events() == []
    assert svc.st["snapshot_last"] == A

    svc.ingest(_frame(B, "2026-11-18 10:00:10"))
    events = svc.take_new_events()
    assert [e["相对刀数"] for e in events] == [2]
    assert events[0]["left"] == B


def test_low_pressure_first_frame_does_not_start_numbering(tmp_path):
    _, svc = _service(tmp_path)
    svc.ingest(_frame(LOW, "2026-11-18 10:00:01"))
    assert svc.take_new_events() == []
    assert svc.st.get("snapshot_last") is None
    assert svc.numbering_snapshot()["next_cut_no"] == 1


def test_normal_change_still_counts_one_cut(tmp_path):
    _, svc = _service(tmp_path)
    svc.ingest(_frame(A, "2026-11-18 10:00:01"))
    svc.ingest(_frame(B, "2026-11-18 10:00:06"))
    assert [e["相对刀数"] for e in svc.take_new_events()] == [1, 2]
    assert svc.numbering_snapshot()["next_cut_no"] == 3


def test_two_frame_branch_still_commits_and_low_frame_is_ignored(tmp_path):
    """源时间不一致时必须连续两帧一致；中途的低压帧不能清掉候选。"""
    _, svc = _service(tmp_path)
    svc.ingest(_frame(A, "2026-11-18 10:00:01", ["2026-11-18 09:59:58"] * 2
                       + ["2026-11-18 09:59:57"] * 2))
    assert svc.take_new_events() == []
    svc.ingest(_frame(A, "2026-11-18 10:00:06", ["2026-11-18 10:00:05"] * 2
                       + ["2026-11-18 10:00:04"] * 2))
    assert [e["相对刀数"] for e in svc.take_new_events()] == [1]

    svc.ingest(_frame(LOW, "2026-11-18 10:00:11", ["2026-11-18 10:00:10"] * 2
                       + ["2026-11-18 10:00:09"] * 2))
    assert svc.take_new_events() == []
    assert svc.st["snapshot_last"] == A


def test_threshold_uses_clean_min_valid_mpa(tmp_path):
    """门控值来自面配置 clean.min_valid_mpa，而不是写死 5。"""
    cfg, svc = _service(tmp_path)
    assert svc.low_mpa == pytest.approx(cfg.clean.min_valid_mpa)
