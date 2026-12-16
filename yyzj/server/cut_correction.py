"""累计刀数时间锚点：预览、冲突检查和事务性历史重编号。"""
from __future__ import annotations

import hashlib
import io
import json
import math
from bisect import bisect_right
from datetime import datetime

import pandas as pd

FMT = "%Y-%m-%d %H:%M:%S"
KEY = "cut_correction_anchors"


def _moment(text):
    """解析历史 cut_time 为 naive datetime；容忍 T 分隔与时区后缀。

    锚点已强制无时区/微秒，历史库里的文本格式不受控，统一在这里归一化，
    避免字符串比较把 ISO 格式误判到锚点区间之外。
    """
    if not text:
        return None
    try:
        value = datetime.fromisoformat(str(text).strip().replace("T", " "))
        if value.tzinfo is not None:
            value = value.astimezone().replace(tzinfo=None)
        return value.replace(microsecond=0)
    except (ValueError, TypeError):
        return None


def normalize(items):
    if not 1 <= len(items) <= 10000:
        raise ValueError("需要 1～10000 条时间与累计刀数记录")
    rows = []
    for i, item in enumerate(items, 2):
        text = str(item.get("time", "")).strip().replace("T", " ")
        try:
            moment = datetime.fromisoformat(text)
            if moment.tzinfo is not None or moment.microsecond:
                raise ValueError()
            count = float(item["count"])
            if isinstance(item["count"], bool) or not math.isfinite(count) or count < 0 or count > 1000000000 or not count.is_integer():
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError(f"第 {i} 行需要有效时间和非负整数累计刀数") from None
        rows.append({"time": moment.strftime(FMT), "count": int(count)})
    rows.sort(key=lambda r: r["time"])
    for a, b in zip(rows, rows[1:]):
        if a["time"] == b["time"]:
            raise ValueError(f"时间重复：{a['time']}")
        if b["count"] < a["count"]:
            raise ValueError(f"累计刀数不能随时间减少：{b['time']}")
    return rows


def parse_xlsx(raw):
    try:
        frame = pd.read_excel(io.BytesIO(raw))
    except Exception as exc:
        raise ValueError("无法读取 xlsx 文件") from exc
    frame.columns = [str(c).strip() for c in frame.columns]
    # 新模板使用英文列名，旧中文模板继续可导入。
    frame = frame.rename(columns={"时间": "time", "累计刀数": "cumulative_cuts"})
    if set(frame.columns) != {"time", "cumulative_cuts"} or len(frame.columns) != 2:
        raise ValueError("表格需要两列：time、cumulative_cuts")
    return normalize([{"time": r["time"], "count": r["cumulative_cuts"]}
                      for r in frame.to_dict("records")])


def template():
    buf = io.BytesIO()
    pd.DataFrame({"time": ["2026-12-01 08:00:00", "2026-12-01 16:00:00"],
                  "cumulative_cuts": [800, 810]}).to_excel(buf, index=False, sheet_name="cut_counts")
    return buf.getvalue()


def plan(c, face, anchors, step, origin=0.0):
    cuts = [dict(r) for r in c.execute("SELECT * FROM cuts WHERE face_id=? ORDER BY cut_time, cut_no", (face,))]
    numbering = [dict(r) for r in c.execute("SELECT * FROM numbering_state WHERE face_id=?", (face,))]
    saved = c.execute("SELECT value FROM settings WHERE key=?", (KEY,)).fetchone()
    token = hashlib.sha256(json.dumps([face, anchors, step, origin, cuts, numbering, saved[0] if saved else None],
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    times = [datetime.strptime(a["time"], FMT) for a in anchors]
    first_time, last_time = times[0], times[-1]
    last = anchors[-1]
    errors, changes, mapping = [], [], {}
    parsed = [(r, _moment(r["cut_time"])) for r in cuts]
    preceding = [r for r, moment in parsed if moment is not None and moment <= last_time]
    tail_shift = last["count"] - int(preceding[-1]["cut_no"]) if preceding else 0
    # 哨兵取 -1，累计刀数允许为 0（normalize 只拒绝负数）。
    previous = -1
    for r, moment in parsed:
        old, new = int(r["cut_no"]), int(r["cut_no"])
        stamp = r["cut_time"]
        if moment is None:
            errors.append(f"第 {old} 刀没有有效时间，无法校正")
            continue
        if first_time <= moment <= last_time:
            j = bisect_right(times, moment) - 1
            a = anchors[j]
            new = a["count"]
            if j + 1 < len(times):
                # 区间内按时间比例向上取整，落在 (前锚点刀数, 后锚点刀数]。
                span = int((times[j + 1] - times[j]).total_seconds())
                elapsed = int((moment - times[j]).total_seconds())
                new += (elapsed * (anchors[j + 1]["count"] - a["count"]) + span - 1) // span
        elif moment > last_time and preceding:
            new += tail_shift
        if new <= previous:
            errors.append(f"{stamp}：原第 {old} 刀校正为 {new}，与前一刀冲突（{previous}）")
        previous = new
        mapping[old] = new
        if new != old:
            changes.append({"time": stamp, "old_cut": old, "new_cut": new,
                            "distance_m": round(float(r["distance_m"] or 0) + (new - old) * step, 4)})
            if changes[-1]["distance_m"] < 0:
                errors.append(f"第 {old} 刀校正后的推进距离小于 0，请核对刀号和起始距离")
    current = max([last["count"]] + list(mapping.values()))
    valid = [(r, moment) for r, moment in parsed if r["cut_no"] in mapping and moment is not None]
    stamps = [moment for _, moment in valid]
    counts = [mapping[r["cut_no"]] for r, _ in valid]
    for a, moment in zip(anchors, times):
        i = bisect_right(stamps, moment)
        if (i and counts[i - 1] > a["count"]) or (i < len(counts) and counts[i] <= a["count"]):
            errors.append(f"{a['time']} 的累计刀数 {a['count']} 与已有记录冲突，请扩大校正时间范围或修正锚点")
    # 没有历史记录时仍可保存累计锚点，从锚点下一刀开始采集。
    latest = cuts[-1] if cuts else None
    next_distance = (float(latest["distance_m"] or 0) + (current - int(latest["cut_no"]) + 1) * step
                     if latest else origin + (current + 1) * step)
    if next_distance < 0:
        errors.append("下一刀推进距离小于 0，请核对累计刀数与工作面起始参数")
    return {"anchors": anchors, "token": token, "changes": changes,
            "changed": len(changes), "errors": errors[:100], "can_apply": not errors,
            "next_cut_no": current + 1, "next_distance_m": round(next_distance, 4)}


def preview(db, face, anchors, step, origin=0.0):
    with db.conn() as c:
        return plan(c, face, normalize(anchors), step, origin)


def apply(db, face, anchors, step, token, origin=0.0):
    anchors = normalize(anchors)
    with db.conn() as c:
        c.execute("BEGIN IMMEDIATE")
        result = plan(c, face, anchors, step, origin)
        if result["token"] != token:
            raise ValueError("数据已发生变化，请重新预览后应用")
        if result["errors"]:
            raise ValueError(result["errors"][0])
        # 临时负号避免主键互换冲突；整批操作在同一事务提交。
        for row in result["changes"]:
            c.execute("UPDATE cuts SET cut_no=? WHERE face_id=? AND cut_no=?",
                      (-row["old_cut"], face, row["old_cut"]))
        for row in result["changes"]:
            c.execute("UPDATE cuts SET cut_no=?, distance_m=? WHERE face_id=? AND cut_no=?",
                      (row["new_cut"], row["distance_m"], face, -row["old_cut"]))
        mapping = {r["old_cut"]: r["new_cut"] for r in result["changes"]}
        gaps = c.execute("SELECT id,cuts_before,cuts_after FROM opc_gaps WHERE face_id=?", (face,)).fetchall()
        for gap in gaps:
            c.execute("UPDATE opc_gaps SET cuts_before=?,cuts_after=? WHERE id=?",
                      (mapping.get(gap["cuts_before"], gap["cuts_before"]),
                       mapping.get(gap["cuts_after"], gap["cuts_after"]), gap["id"]))
        c.execute("DELETE FROM predictions WHERE face_id=?", (face,))
        # 编号来源变了，旧模型一律不可上线；与是否改到历史逐刀记录无关。
        # 激活识别器的 key 只由识别器 ID 决定，按面精确清理放在 API 层处理。
        c.execute("UPDATE model_versions SET status='rejected', note=? WHERE face_id=?",
                  ("历史刀数校正后需重新训练", face))
        c.execute("INSERT OR REPLACE INTO settings(key,value) VALUES (?,?)",
                  (KEY, json.dumps(anchors, ensure_ascii=False)))
        c.execute("INSERT OR REPLACE INTO numbering_state(face_id,next_cut_no,next_distance_m,updated_at) VALUES (?,?,?,?)",
                  (face, result["next_cut_no"], result["next_distance_m"], datetime.now().strftime(FMT)))
        # 原编号的 gap/anchor 不再能作为当前解释依据；删除前写审计快照，保证可追溯。
        removed_anchors = [dict(r) for r in c.execute(
            "SELECT * FROM cut_anchors WHERE face_id=?", (face,)).fetchall()]
        removed_gaps = [dict(r) for r in c.execute(
            "SELECT * FROM opc_gaps WHERE face_id=? AND note LIKE 'operator anchor%'", (face,)).fetchall()]
        c.execute("DELETE FROM cut_anchors WHERE face_id=?", (face,))
        c.execute("DELETE FROM opc_gaps WHERE face_id=? AND note LIKE 'operator anchor%'", (face,))
        c.execute("INSERT INTO events(ts,type,data) VALUES (?,?,?)", (datetime.now().strftime(FMT),
                  "cut_correction", json.dumps({"anchors": anchors, "changes": result["changes"],
                                                "removed_anchors": removed_anchors,
                                                "removed_gaps": removed_gaps}, ensure_ascii=False)))
    return result
