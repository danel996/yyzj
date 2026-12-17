# -*- coding: utf-8 -*-
"""逐刀快照识别器：整帧压力“稳定地变化一次”就记一刀；整帧低压视为停机。

适用于 40180 验收：mock 按真实数据逐刀回放，并在第 951–1000 刀写 0–5 MPa 停机段。
刀号/距离编号、锚点、state 等由平台层 CutTracker 负责，这里只判刀。

判刀规则：
- 一帧里有效支架不足一半，整帧忽略（读数不完整，不能拿来比较）；
- 一帧里所有有效压力都低于 ``low_mpa``（clean.min_valid_mpa，默认 5 MPa）时，
  视为停机/未初撑，整帧忽略，且不覆盖上一刀快照；
- 与“上一刀快照”在共同有效的支架上逐点比较，任意一架不同即视为变化；
- 整帧所有支架的“源时间”（OPC SourceTimestamp，秒级）都相同时，说明这一帧是一次性写完的完整帧，
  **当轮直接确认新刀**，刀号与实测曲线同步变化（mock 每帧所有点位用同一个时间戳写入）；
- 否则（源时间缺失或不一致，可能读到写到一半的混合帧）变化的新帧必须**连续两帧一致**才确认新刀；
- 新刀时间取该稳定帧第一次出现的时刻；
- 重启后第一帧与上一刀相同则不重复计刀。
"""
from __future__ import annotations

import logging
import math

import pandas as pd

from yyzj.ingest.recognizer.tracker import COLUMNS, CutTracker, time_fmt

log = logging.getLogger("yyzj.recognizer.snapshot40180")

# 一帧中有效支架占比低于它就整帧忽略
MIN_VALID_RATIO = 0.5
EPS = 1e-6
DEFAULT_LOW_MPA = 5.0


def _same(a, b) -> bool:
    """在两帧共同有效的支架上逐点比较；没有任何共同点时视为不同。"""
    shared = 0
    for x, y in zip(a, b):
        if x is None or y is None:
            continue
        shared += 1
        if abs(float(x) - float(y)) > EPS:
            return False
    return shared > 0


def _atomic_frame(df) -> bool:
    """整帧每个支架都有源时间且全部相同：一次性写完的完整帧。"""
    if "源时间" not in df.columns or df.empty:
        return False
    stamps = df["源时间"].tolist()
    if any(pd.isna(x) or not str(x).strip() for x in stamps):
        return False
    return len({str(x).strip() for x in stamps}) == 1


class SnapshotService(CutTracker):
    """逐刀快照识别服务，带停机低压门控。"""

    def __init__(self, *args, low_mpa: float = DEFAULT_LOW_MPA, **kwargs):
        self.low_mpa = float(low_mpa)
        super().__init__(*args, **kwargs)

    def seed(self, last_values) -> bool:
        """state 里没有上一刀快照时，用库里最后一刀的压力补上；返回是否生效。"""
        if self.st.get("snapshot_last") is not None or not last_values:
            return False
        values = [None if (v is None or not math.isfinite(float(v))) else float(v)
                  for v in list(last_values)[:self.n]]
        values += [None] * (self.n - len(values))
        self.st["snapshot_last"] = values
        self.save()
        return True

    def pause_for_maintenance(self):
        self.st["snapshot_cand"] = None
        super().pause_for_maintenance()

    def _all_low(self, left) -> bool:
        values = [float(v) for v in left if v is not None]
        return bool(values) and max(values) < self.low_mpa

    def ingest(self, frame, flush=False):
        missing = [c for c in COLUMNS if c not in frame]
        if missing:
            raise ValueError(f"缺少输入字段: {missing}")
        df = frame.copy()
        times = pd.to_datetime(df["采集时间"], errors="coerce")
        support_ids = pd.to_numeric(df["支架编号"], errors="coerce")
        df.loc[:, "采集时间"] = times
        df.loc[:, "支架编号"] = support_ids
        df = df.dropna(subset=["采集时间", "支架编号"])
        if df.empty:
            return
        rec = self._minute_record(df.drop_duplicates(["支架编号"], keep="last"))
        # 快照按帧时刻精确到秒；同一刀以第一次稳定出现的时间为准
        rec["t"] = time_fmt(df.iloc[0]["采集时间"])
        left = rec["l"]
        if sum(v is not None for v in left) < max(1, math.ceil(self.n * MIN_VALID_RATIO)):
            return
        if self._all_low(left):
            # 停机段：不产生候选刀，也不覆盖上一刀快照；恢复后仍与停机前的刀比较
            if self.st.get("snapshot_cand") is not None:
                self.st["snapshot_cand"] = None
                self.save()
            return
        last = self.st.get("snapshot_last")
        cand = self.st.get("snapshot_cand")

        if self._in_maintenance(pd.Timestamp(rec["t"])):
            # 检修期间不计刀；静默吸收当前快照，避免恢复后把它当成新刀
            self.st["snapshot_last"] = left
            self.st["snapshot_cand"] = None
            self.save()
            return
        if last is not None and _same(left, last):
            if cand is not None:
                self.st["snapshot_cand"] = None
                self.save()
            return
        if _atomic_frame(df):
            # 完整帧：不必等下一轮，当轮确认，避免刀号比曲线晚一个采集周期
            self._commit({"t": rec["t"], "l": left, "r": rec["r"],
                          "source_time": rec.get("source_time")})
            return
        if cand is None or not _same(left, cand["l"]):
            # 与上一刀不同，但还没连续两帧一致：先记为候选
            self.st["snapshot_cand"] = {"t": rec["t"], "l": left, "r": rec["r"],
                                        "source_time": rec.get("source_time")}
            self.save()
            return
        self._commit(cand)

    def _commit(self, cand: dict) -> None:
        n = int(self.st.get("next_cut_no") or self.start_cut)
        distance = round(float(self.st.get("next_distance_m")
                               or (self.base_distance + self.advance)), 4)
        event = dict(
            相对刀数=n, 推进距离_m=distance, 进刀时间=cand["t"], 压力采样时间=cand["t"],
            源时间=cand.get("source_time"), 活动评分=1.0,
            传播方向="不确定", 方向置信度=0.0, 有效响应分区数=0, 方向Spearman=0.0,
            前70区域响应覆盖=0.0, 后30区域辅助覆盖=0.0,
            复核说明="逐刀快照：整帧压力变化即新刀",
            状态="逐刀快照候选，非现场确认完整刀",
            left=cand["l"], right=cand["r"], delivered=False)
        self.st["events"].append(event)
        self.st["next_cut_no"] = n + 1
        self.st["next_distance_m"] = round(distance + self.advance, 4)
        self.st["last_event"] = cand["t"]
        self.st["snapshot_last"] = cand["l"]
        self.st["snapshot_cand"] = None
        self.save()
