"""识别 state：裁剪保留、原子写、损坏报错。"""
import json

import pytest

from yyzj.ingest.recognizer import tracker as tr
from yyzj.server.app import _reset_recognizer_state


def _tracker(path):
    return tr.CutTracker(path, supports=2, advance=1.0, start_cut=1)


def _event(no, delivered):
    return {"相对刀数": no, "推进距离_m": float(no), "进刀时间": f"2026-01-01 00:{no % 60:02d}:00",
            "left": [1.0, 2.0], "right": [1.0, 2.0], "delivered": delivered}


def test_compact_keeps_undelivered_and_recent_delivered(tmp_path):
    t = _tracker(tmp_path / "s.json")
    n = tr.KEEP_DELIVERED_EVENTS + 30
    t.st["events"] = [_event(i, True) for i in range(1, n + 1)]
    t.st["decisions"] = [{"i": i} for i in range(tr.KEEP_DECISIONS + 500)]
    t._delivered = n
    # 识别器新增 2 条未交付候选刀（还没被 take_new_events 取走）
    t.st["events"] += [_event(n + 1, False), _event(n + 2, False)]
    t.st["next_cut_no"], t.st["next_distance_m"] = n + 3, float(n + 3)
    t.save()

    events = t.st["events"]
    assert len(events) == tr.KEEP_DELIVERED_EVENTS + 2
    assert [e["相对刀数"] for e in events[-2:]] == [n + 1, n + 2]
    assert len(t.st["decisions"]) == tr.KEEP_DECISIONS
    assert t.st["decisions"][-1] == {"i": tr.KEEP_DECISIONS + 499}
    # 交付游标随裁剪平移：未交付的两刀仍能被取到，且只取一次
    assert [e["相对刀数"] for e in t.take_new_events()] == [n + 1, n + 2]
    assert t.take_new_events() == []
    assert t.event_count() == n + 2
    assert t.numbering_snapshot()["next_cut_no"] == n + 3

    again = _tracker(tmp_path / "s.json")          # 重启后同样一致
    assert again.event_count() == n + 2 and again.numbering_snapshot()["next_cut_no"] == n + 3


def test_undelivered_events_are_never_trimmed(tmp_path):
    """未交付刀（重放要用）即使很旧也保留。"""
    t = _tracker(tmp_path / "s.json")
    n = tr.KEEP_DELIVERED_EVENTS + 10
    t.st["events"] = [_event(1, False)] + [_event(i, True) for i in range(2, n + 2)]
    t._delivered = len(t.st["events"])
    t.save()
    assert t.st["events"][0]["相对刀数"] == 1
    assert [e["相对刀数"] for e in t.replayable_events(set())] == [1]


def test_corrupt_state_raises_instead_of_starting_over(tmp_path):
    path = tmp_path / "s.json"
    path.write_text("{坏", encoding="utf-8")
    with pytest.raises(ValueError, match="识别 state 损坏"):
        _tracker(path)


def test_recognizer_change_moves_state_file(tmp_path):
    path = tmp_path / "s.json"
    t = _tracker(path)
    t.set_anchor(30, 30.0)
    moved = _reset_recognizer_state(path)
    assert moved and not path.exists()
    assert json.loads(open(moved, encoding="utf-8").read())["next_cut_no"] == 30
    # 换识别器后没有旧 state：不会从任何备份里把刀号读回来
    assert _tracker(path).numbering_snapshot()["next_cut_no"] == 1


def test_forward_jump_beyond_threshold_raises(tmp_path):
    """时钟大幅前跳：不补空 bin，也不无限循环，直接报错让人处理。"""
    t = _TrackerForJump(tmp_path / "s.json", supports=2, advance=1.0, decision_minutes=5)
    t.st["bins"] = [dict(t="2026-01-01 10:00:00", l=[30.0, 30.0], r=[30.0, 30.0],
                         received_supports=2, source_time=None)]
    t._decision = lambda rec: None
    rec = dict(t="2030-01-01 10:00:00", l=[30.0, 30.0], r=[30.0, 30.0],
               received_supports=2, source_time=None)
    with pytest.raises(ValueError, match="疑似时钟跳变"):
        t._finish_minute(rec)


class _TrackerForJump(tr.CutTracker):
    """只测 `_finish_minute` 的补空逻辑，不落盘。"""

    def save(self):
        pass
