"""40180 mock：阶段边界、停机帧和进度刀号。"""
from __future__ import annotations

import pytest

from yyzj.ingest import mock_opcua_40180 as mock


def test_face_constants():
    cfg = mock.demo_config()
    assert cfg.face.id == "40180"
    assert cfg.face.n_supports == 221
    assert cfg.face.step_m == 1.0
    assert cfg.source.url == "opc.tcp://127.0.0.1:40180"
    assert cfg.source.demo_cut_seconds == 5.0


def test_phase_boundaries():
    plan = mock.ReplayPlan(n_supports=4)
    assert plan.phase(801) == "normal"
    assert plan.phase(900) == "normal"
    assert plan.phase(901) == "normal"
    assert plan.phase(950) == "normal"
    assert plan.phase(951) == "fault"
    assert plan.phase(1000) == "fault"
    assert plan.phase(1025) == "after"


def test_pause_and_resume_points():
    plan = mock.ReplayPlan(n_supports=4)
    assert plan.pause_after(900) is True
    assert plan.pause_after(899) is False
    assert plan.resume_cut == 901
    assert plan.fault_start == 951 and plan.fault_end == 1000


def test_fault_frame_is_low_and_progress_frozen():
    plan = mock.ReplayPlan(n_supports=4)
    assert plan.fault_frame() == [2.5, 2.5, 2.5, 2.5]
    assert plan.progress(950) == 950
    assert plan.progress(951) == 950
    assert plan.progress(1000) == 950


def test_planned_cuts_default_range():
    plan = mock.ReplayPlan(n_supports=4)
    assert plan.first_cut == 801
    assert plan.last_cut == 1025
    assert plan.fault_cut_count == 50
    assert plan.data_cut_count == 225


def test_invalid_support_count_is_rejected():
    with pytest.raises(ValueError):
        mock.ReplayPlan(n_supports=0)


def test_resume_counter_only_triggers_once():
    """demo/resume 是递增计数器：值只前进一次，重复读不重复恢复。"""
    import asyncio

    class Node:
        value = 0

        async def read_value(self):
            return self.value

    node = Node()
    seen = {"value": 0}
    assert asyncio.run(mock._take_counter(node, seen)) is False
    node.value = 1
    assert asyncio.run(mock._take_counter(node, seen)) is True
    assert asyncio.run(mock._take_counter(node, seen)) is False

