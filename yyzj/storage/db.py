"""本地库 var/yyzj.db（SQLite WAL），服务进程与训练器共享。

cuts.status: pending | approved | auto_approved | rejected
cuts.source: history（上传的历史导入） | opcua / mock（实时采集） | sim（仿真）
model_versions.status: active | candidate | archived | rejected
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from algorithms.registry import DEFAULT_ALGORITHM

APPROVED = ("approved", "auto_approved")

SCHEMA = """
CREATE TABLE IF NOT EXISTS cuts (
    face_id TEXT NOT NULL, cut_no INTEGER NOT NULL, distance_m REAL, cut_time TEXT,
    vals TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, qc TEXT,
    excluded TEXT, reviewer TEXT, reviewed_at TEXT, reason TEXT, ingested_at TEXT,
    time_source TEXT,
    PRIMARY KEY (face_id, cut_no)
);
CREATE INDEX IF NOT EXISTS ix_cuts_status ON cuts(face_id, status);
-- 采集中断记录：只记事实，不参与计刀判定；in_maintenance=1 表示落在制度检修窗内
CREATE TABLE IF NOT EXISTS opc_gaps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    face_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT,
    seconds REAL, in_maintenance INTEGER NOT NULL DEFAULT 0,
    cuts_before INTEGER, cuts_after INTEGER, confirmed_missing INTEGER,
    note TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_gaps_face ON opc_gaps(face_id, started_at);
CREATE TABLE IF NOT EXISTS model_versions (
    version TEXT PRIMARY KEY, face_id TEXT, status TEXT, mode TEXT, created_at TEXT,
    activated_at TEXT, train_from_cut INTEGER, train_to_cut INTEGER, includes_sim INTEGER,
    metrics TEXT, note TEXT, algorithm TEXT NOT NULL DEFAULT '__DEFAULT_ALGORITHM__'
);
CREATE TABLE IF NOT EXISTS predictions (
    face_id TEXT, target_cut INTEGER, algorithm TEXT NOT NULL DEFAULT '__DEFAULT_ALGORITHM__',
    base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT, mae REAL, baseline_mae REAL,
    PRIMARY KEY (face_id, target_cut, algorithm)
);
CREATE INDEX IF NOT EXISTS ix_predictions_alg ON predictions(face_id, algorithm, target_cut DESC);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS counters (
    name TEXT PRIMARY KEY, value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, type TEXT, data TEXT
);
-- 操作员刀号标定：只追加，不覆盖；只影响下一刀（mode 列保留给老记录：retro/confirm）
CREATE TABLE IF NOT EXISTS cut_anchors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    face_id TEXT NOT NULL, anchor_cut INTEGER NOT NULL, anchor_distance_m REAL,
    mode TEXT NOT NULL DEFAULT 'forward', operator TEXT, note TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_anchors_face ON cut_anchors(face_id, id DESC);
-- 编号状态：next_* 是下一刀编号/距离；confirmed_until_cut/numbering_confirmed 是已废弃的
-- burn-in 门禁列，保留不删、代码不再读
CREATE TABLE IF NOT EXISTS numbering_state (
    face_id TEXT PRIMARY KEY, confirmed_until_cut INTEGER NOT NULL DEFAULT 0,
    numbering_confirmed INTEGER NOT NULL DEFAULT 0,
    next_cut_no INTEGER, next_distance_m REAL, updated_at TEXT
);
 -- 原始分钟证据：每分钟一行（左右两路数组 JSON），保留天数见 source.minutes_keep_days
CREATE TABLE IF NOT EXISTS opc_minutes (
    face_id TEXT NOT NULL, minute TEXT NOT NULL, left TEXT, right TEXT, created_at TEXT,
    PRIMARY KEY (face_id, minute)
);
CREATE INDEX IF NOT EXISTS ix_opc_minutes_face ON opc_minutes(face_id, minute DESC);
"""
SCHEMA = SCHEMA.replace("__DEFAULT_ALGORITHM__", DEFAULT_ALGORITHM)

# 打开库时只比对关键表的列名。结构对不上说明程序与库不是同一次部署的，
# 直接报错让人删掉工作面重新部署，不做任何自动修复。
REQUIRED_COLUMNS = {
    "cuts": {"face_id", "cut_no", "distance_m", "cut_time", "vals", "source", "status",
             "qc", "excluded", "reviewer", "reviewed_at", "reason", "ingested_at", "time_source"},
    "opc_gaps": {"id", "face_id", "started_at", "ended_at", "seconds", "in_maintenance",
                 "cuts_before", "cuts_after", "confirmed_missing", "note", "created_at"},
    "model_versions": {"version", "face_id", "status", "mode", "created_at", "activated_at",
                       "train_from_cut", "train_to_cut", "includes_sim", "metrics", "note",
                       "algorithm"},
    "predictions": {"face_id", "target_cut", "algorithm", "base_cut", "model_version", "vals",
                    "created_at", "mae", "baseline_mae"},
    "settings": {"key", "value"},
    "counters": {"name", "value"},
    "events": {"id", "ts", "type", "data"},
    "cut_anchors": {"id", "face_id", "anchor_cut", "anchor_distance_m", "mode", "operator",
                    "note", "created_at"},
    "numbering_state": {"face_id", "confirmed_until_cut", "numbering_confirmed",
                        "next_cut_no", "next_distance_m", "updated_at"},
    "opc_minutes": {"face_id", "minute", "left", "right", "created_at"},
}


def _check_schema(c, path: Path) -> None:
    for table, required in REQUIRED_COLUMNS.items():
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        missing = required - cols
        if missing:
            raise RuntimeError(
                f"业务库结构与程序不一致（{table} 缺少列：{', '.join(sorted(missing))}）；"
                f"请删除 var/faces/<id>/ 后重新部署该工作面（当前库：{path}）")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dumps(v):
    return None if v is None else json.dumps(v, ensure_ascii=False)


def _loads(s):
    return None if s is None else json.loads(s)


def to_json_values(values) -> list:
    """数组转 JSON 列表，NaN 存为 null。"""
    out = []
    for x in values:
        x = None if x is None else float(x)
        out.append(None if x is None or x != x else round(x, 3))
    return out


class Db:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if tables - {"sqlite_sequence"}:
                _check_schema(c, self.path)
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=30000")
        try:
            with c:
                yield c
        finally:
            c.close()

    def backup(self, dest: Path) -> Path:
        """VACUUM INTO 做整库快照；回溯重编号前调用，失败会让调用方中止操作。"""
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        c = sqlite3.connect(self.path, timeout=30)
        try:
            c.execute("VACUUM INTO ?", (str(dest),))
        finally:
            c.close()
        return dest

    # ---------- cuts ----------
    def _cut_row(self, r) -> dict:
        d = dict(r)
        d["values"] = _loads(d.pop("vals"))
        d["qc"] = _loads(d["qc"])
        d["excluded"] = _loads(d["excluded"]) or []
        return d

    def insert_cut(self, face_id, cut_no, distance_m, cut_time, values, source, status, qc,
                   excluded=None, *, time_source=None) -> bool:
        """excluded: 质检自动剔除的支架号，入库即视为无效（不参与训练/推理目标）。

        time_source: cut_time 的时钟来源（opc/local/mock）。
        """
        with self.conn() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO cuts (face_id, cut_no, distance_m, cut_time, vals, source, status, qc,"
                " excluded, ingested_at, time_source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (face_id, int(cut_no), distance_m, cut_time, _dumps(to_json_values(values)), source, status,
                 _dumps(qc), _dumps(sorted(set(excluded or []))), now(), time_source))
            return cur.rowcount == 1

    def upsert_cut(self, face_id, cut_no, distance_m, cut_time, values, source, status, qc,
                   excluded=None, *, time_source=None) -> bool:
        """历史重导入：同一刀号覆盖旧记录（普通采集仍用 insert_cut 的 IGNORE 语义）。"""
        with self.conn() as c:
            c.execute(
                "INSERT INTO cuts (face_id, cut_no, distance_m, cut_time, vals, source, status, qc,"
                " excluded, ingested_at, time_source) VALUES (?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(face_id, cut_no) DO UPDATE SET distance_m=excluded.distance_m,"
                " cut_time=excluded.cut_time, vals=excluded.vals, source=excluded.source,"
                " status=excluded.status, qc=excluded.qc, excluded=excluded.excluded,"
                " ingested_at=excluded.ingested_at, time_source=excluded.time_source",
                (face_id, int(cut_no), distance_m, cut_time, _dumps(to_json_values(values)), source, status,
                 _dumps(qc), _dumps(sorted(set(excluded or []))), now(), time_source))
            return True

    def max_cut(self, face_id) -> int:
        with self.conn() as c:
            r = c.execute("SELECT MAX(cut_no) FROM cuts WHERE face_id=?", (face_id,)).fetchone()
            return int(r[0]) if r[0] is not None else 0

    def history_baseline(self, face_id) -> dict | None:
        """历史数据的末刀（演示面回滚基线）；没有历史返回 None。"""
        with self.conn() as c:
            r = c.execute(
                "SELECT cut_no, distance_m FROM cuts WHERE face_id=? AND source='history'"
                " ORDER BY cut_no DESC LIMIT 1", (face_id,)).fetchone()
        if r is None:
            return None
        return {"cut_no": int(r[0]), "distance_m": float(r[1] or 0.0)}

    def cut_times(self, face_id) -> list[str]:
        """按刀号升序的进刀时间（只取非空）；演示节奏用它算历史刀间隔中位数和时钟起点。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT cut_time FROM cuts WHERE face_id=? AND cut_time IS NOT NULL "
                "AND cut_time<>'' ORDER BY cut_no", (face_id,)).fetchall()
        return [str(r[0]) for r in rows]

    def cut_nos(self, face_id) -> set[int]:
        """该面已入库的所有刀号集合；启动重放用它判断缺口，不用 max_cut 当水位线。"""
        with self.conn() as c:
            rows = c.execute("SELECT cut_no FROM cuts WHERE face_id=?", (face_id,)).fetchall()
        return {int(r[0]) for r in rows}

    def get_cut(self, face_id, cut_no) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM cuts WHERE face_id=? AND cut_no=?", (face_id, int(cut_no))).fetchone()
            return self._cut_row(r) if r else None

    def prev_cuts(self, face_id, before_cut, n) -> list[dict]:
        """before_cut 之前的 n 刀（按刀号升序）。"""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM cuts WHERE face_id=? AND cut_no<? ORDER BY cut_no DESC LIMIT ?",
                             (face_id, int(before_cut), int(n))).fetchall()
        return [self._cut_row(r) for r in reversed(rows)]

    def recent_cuts(self, face_id, n) -> list[dict]:
        return self.prev_cuts(face_id, 2 ** 62, n)

    def list_cuts(self, face_id, from_cut=None, to_cut=None, status=None, limit=500, desc=False) -> list[dict]:
        q, a = "SELECT * FROM cuts WHERE face_id=?", [face_id]
        if from_cut is not None:
            q += " AND cut_no>=?"; a.append(int(from_cut))
        if to_cut is not None:
            q += " AND cut_no<=?"; a.append(int(to_cut))
        if status:
            st = status if isinstance(status, (list, tuple)) else [status]
            q += f" AND status IN ({','.join('?' * len(st))})"; a += list(st)
        q += f" ORDER BY cut_no {'DESC' if desc else 'ASC'} LIMIT ?"; a.append(int(limit))
        with self.conn() as c:
            return [self._cut_row(r) for r in c.execute(q, a).fetchall()]

    def all_cuts(self, face_id) -> list[dict]:
        return self.list_cuts(face_id, limit=10 ** 9)

    def count_status(self, face_id, status, after_cut=None) -> int:
        st = status if isinstance(status, (list, tuple)) else [status]
        q = f"SELECT COUNT(*) FROM cuts WHERE face_id=? AND status IN ({','.join('?' * len(st))})"
        a = [face_id, *st]
        if after_cut is not None:
            q += " AND cut_no>?"; a.append(int(after_cut))
        with self.conn() as c:
            return int(c.execute(q, a).fetchone()[0])

    def review_cut(self, face_id, cut_no, status, reviewer, reason=None, excluded=None) -> bool:
        with self.conn() as c:
            cur = c.execute(
                "UPDATE cuts SET status=?, reviewer=?, reviewed_at=?, reason=?, excluded=? WHERE face_id=? AND cut_no=?",
                (status, reviewer, now(), reason, _dumps(sorted(set(excluded or []))), face_id, int(cut_no)))
            return cur.rowcount == 1

    def set_cut_status(self, face_id, cut_no, status, qc=None) -> bool:
        """系统自动升级审核状态（回归/偏差）；qc 不为空时一并写回 review_reason。"""
        with self.conn() as c:
            if qc is None:
                cur = c.execute("UPDATE cuts SET status=? WHERE face_id=? AND cut_no=?",
                                (status, face_id, int(cut_no)))
            else:
                cur = c.execute("UPDATE cuts SET status=?, qc=? WHERE face_id=? AND cut_no=?",
                                (status, _dumps(qc), face_id, int(cut_no)))
            return cur.rowcount == 1

    def delete_cuts_by_source(self, face_id, source) -> int:
        with self.conn() as c:
            c.execute("DELETE FROM predictions WHERE face_id=? AND target_cut IN "
                      "(SELECT cut_no FROM cuts WHERE face_id=? AND source=?)", (face_id, face_id, source))
            return c.execute("DELETE FROM cuts WHERE face_id=? AND source=?", (face_id, source)).rowcount

    def rewind_demo(self, face_id, *, start_cut: int, next_distance_m: float) -> dict:
        """把演示面回滚到“只剩历史刀”的状态，模型和模型版本不动。

        一个事务内删除本轮演示产生的刀、预测、标定、缺口、分钟证据和告警，
        并把编号状态恢复到历史末刀之后。事件 id 不重置，保持 last_event_id 单调。
        """
        history_max = int(start_cut) - 1
        with self.conn() as c:
            deleted = {
                "cuts": c.execute(
                    "DELETE FROM cuts WHERE face_id=? AND (cut_no>? OR source<>'history')",
                    (face_id, history_max)).rowcount,
                "predictions": c.execute(
                    "DELETE FROM predictions WHERE face_id=? AND target_cut>?",
                    (face_id, history_max)).rowcount,
                "anchors": c.execute(
                    "DELETE FROM cut_anchors WHERE face_id=?", (face_id,)).rowcount,
                "gaps": c.execute(
                    "DELETE FROM opc_gaps WHERE face_id=?", (face_id,)).rowcount,
                "minutes": c.execute(
                    "DELETE FROM opc_minutes WHERE face_id=?", (face_id,)).rowcount,
                "alerts": c.execute(
                    "DELETE FROM events WHERE type='alert'").rowcount,
            }
            c.execute(
                "INSERT OR REPLACE INTO numbering_state"
                " (face_id, confirmed_until_cut, numbering_confirmed, next_cut_no,"
                " next_distance_m, updated_at) VALUES (?,?,?,?,?,?)",
                (face_id, history_max, 0, int(start_cut), float(next_distance_m), now()))
        return deleted

    # ---------- opc_gaps（缺口记录器：只记事实，不参与计刀） ----------
    @staticmethod
    def _gap_row(r) -> dict:
        d = dict(r)
        if "in_maintenance" in d:
            d["in_maintenance"] = bool(d["in_maintenance"])
        return d

    def add_gap(self, face_id, started_at, *, in_maintenance=False, cuts_before=None,
                note=None) -> int:
        with self.conn() as c:
            return int(c.execute(
                "INSERT INTO opc_gaps (face_id, started_at, in_maintenance, cuts_before, note,"
                " created_at) VALUES (?,?,?,?,?,?)",
                (face_id, str(started_at), int(bool(in_maintenance)),
                 None if cuts_before is None else int(cuts_before), note, now())).lastrowid)

    def add_anchor_gap(self, face_id, started_at, cuts_before, cuts_after,
                       confirmed_missing, note=None) -> int:
        """标定跳号：记录为一条已闭合缺口，confirmed_missing 是操作员确认漏掉的刀数。

        新刀到来前重新标定（纠正手误）时，同一 cuts_before 的旧标定缺口作废，
        换成本次的，保证缺口记录只反映最后一次标定。
        """
        with self.conn() as c:
            c.execute("DELETE FROM opc_gaps WHERE face_id=? AND cuts_before=?"
                      " AND note LIKE 'operator anchor%'", (face_id, int(cuts_before)))
            return int(c.execute(
                "INSERT INTO opc_gaps (face_id, started_at, ended_at, seconds, in_maintenance,"
                " cuts_before, cuts_after, confirmed_missing, note, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?)",
                (face_id, str(started_at), now(), None, 0, int(cuts_before), int(cuts_after),
                 int(confirmed_missing),
                 "operator anchor" + (f"：{note}" if note else ""), now())).lastrowid)

    def close_gap(self, gap_id, ended_at, *, seconds=None, cuts_after=None) -> bool:
        with self.conn() as c:
            cur = c.execute("UPDATE opc_gaps SET ended_at=?, seconds=?, cuts_after=?"
                            " WHERE id=? AND ended_at IS NULL",
                            (str(ended_at), seconds, None if cuts_after is None else int(cuts_after),
                             int(gap_id)))
            return cur.rowcount == 1

    def open_gap(self, face_id) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM opc_gaps WHERE face_id=? AND ended_at IS NULL"
                          " ORDER BY id DESC LIMIT 1", (face_id,)).fetchone()
        return self._gap_row(r) if r else None

    def list_gaps(self, face_id, limit=200) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM opc_gaps WHERE face_id=? ORDER BY id DESC LIMIT ?",
                             (face_id, int(limit))).fetchall()
        return [self._gap_row(r) for r in rows]

    def add_anchor(self, face_id, anchor_cut, anchor_distance_m=None, *, mode="forward",
                   operator=None, note=None) -> int:
        with self.conn() as c:
            return int(c.execute(
                "INSERT INTO cut_anchors (face_id, anchor_cut, anchor_distance_m, mode, operator,"
                " note, created_at) VALUES (?,?,?,?,?,?,?)",
                (face_id, int(anchor_cut),
                 None if anchor_distance_m is None else float(anchor_distance_m),
                 str(mode), operator, note, now())).lastrowid)

    def list_anchors(self, face_id, limit=50) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM cut_anchors WHERE face_id=? ORDER BY id DESC LIMIT ?",
                             (face_id, int(limit))).fetchall()
        return [dict(r) for r in rows]

    # ---------- numbering（编号状态 / 训练门禁 / 原始分钟证据） ----------
    def get_numbering(self, face_id) -> dict:
        with self.conn() as c:
            r = c.execute("SELECT * FROM numbering_state WHERE face_id=?", (face_id,)).fetchone()
        if r is None:
            return {"face_id": face_id, "confirmed_until_cut": 0,
                    "numbering_confirmed": 0, "next_cut_no": None,
                    "next_distance_m": None, "updated_at": None}
        return dict(r)

    def set_numbering(self, face_id, **fields) -> dict:
        cur = self.get_numbering(face_id)
        for key in ("confirmed_until_cut", "numbering_confirmed", "next_cut_no", "next_distance_m"):
            if key in fields and fields[key] is not None:
                cur[key] = fields[key]
        cur["confirmed_until_cut"] = int(cur["confirmed_until_cut"] or 0)
        cur["numbering_confirmed"] = 1 if cur.get("numbering_confirmed") else 0
        if cur["next_cut_no"] is not None:
            cur["next_cut_no"] = int(cur["next_cut_no"])
        if cur["next_distance_m"] is not None:
            cur["next_distance_m"] = float(cur["next_distance_m"])
        with self.conn() as c:
            c.execute(
                "INSERT OR REPLACE INTO numbering_state"
                " (face_id, confirmed_until_cut, numbering_confirmed, next_cut_no,"
                " next_distance_m, updated_at) VALUES (?,?,?,?,?,?)",
                (face_id, cur["confirmed_until_cut"], cur["numbering_confirmed"],
                 cur["next_cut_no"], cur["next_distance_m"], now()))
        return self.get_numbering(face_id)

    def upsert_minute(self, face_id, minute, left, right) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO opc_minutes (face_id, minute, left, right, created_at)"
                " VALUES (?,?,?,?,?) ON CONFLICT(face_id, minute)"
                " DO UPDATE SET left=excluded.left, right=excluded.right",
                (face_id, str(minute), _dumps(to_json_values(left)),
                 _dumps(to_json_values(right)), now()))

    def upsert_minutes(self, face_id, rows: list[dict]) -> int:
        """批量补录原始分钟证据（只写 opc_minutes，不计刀、不改 cuts）。"""
        with self.conn() as c:
            for r in rows:
                c.execute(
                    "INSERT INTO opc_minutes (face_id, minute, left, right, created_at)"
                    " VALUES (?,?,?,?,?) ON CONFLICT(face_id, minute)"
                    " DO UPDATE SET left=excluded.left, right=excluded.right",
                    (face_id, str(r["minute"]), _dumps(to_json_values(r["left"])),
                     _dumps(to_json_values(r["right"])), now()))
        return len(rows)

    def prune_minutes(self, face_id, before_minute) -> int:
        with self.conn() as c:
            return c.execute("DELETE FROM opc_minutes WHERE face_id=? AND minute<?",
                             (face_id, str(before_minute))).rowcount

    def list_minutes(self, face_id, start=None, end=None, limit=20000) -> list[dict]:
        q = "SELECT minute, left, right FROM opc_minutes WHERE face_id=?"
        args: list = [face_id]
        if start:
            q += " AND minute>=?"; args.append(str(start))
        if end:
            q += " AND minute<=?"; args.append(str(end))
        q += " ORDER BY minute DESC LIMIT ?"; args.append(int(limit))
        with self.conn() as c:
            rows = c.execute(q, args).fetchall()
        out = []
        for r in reversed(rows):
            out.append({"minute": r["minute"], "left": _loads(r["left"]) or [],
                        "right": _loads(r["right"]) or []})
        return out

    def latest_minute(self, face_id) -> str | None:
        """最近一条分钟证据的时间；热力图默认窗口以它为终点（演示面业务时间不等于墙钟）。"""
        with self.conn() as c:
            r = c.execute("SELECT MAX(minute) FROM opc_minutes WHERE face_id=?", (face_id,)).fetchone()
        return str(r[0]) if r and r[0] else None

    def minute_fingerprint(self, face_id, start=None, end=None, limit=20000) -> dict:
        """Raw minute evidence health check: fingerprints only, never the 221-channel arrays.

        When ingestion is alive but the OPC source is frozen, row count keeps growing
        while the number of distinct snapshots stays at 1 — those two values expose it.
        """
        q = "SELECT minute, left, right FROM opc_minutes WHERE face_id=?"
        args: list = [face_id]
        if start:
            q += " AND minute>=?"; args.append(str(start))
        if end:
            q += " AND minute<=?"; args.append(str(end))
        q += " ORDER BY minute DESC LIMIT ?"; args.append(int(limit))
        with self.conn() as c:
            rows = c.execute(q, args).fetchall()
        if not rows:
            return {"rows": 0, "distinct": 0, "first": None, "last": None,
                    "unchanged_minutes": 0, "frozen": False}
        newest = (rows[0]["left"], rows[0]["right"])
        unchanged = 0
        for r in rows:  # newest first: count minutes with the same snapshot
            if (r["left"], r["right"]) != newest:
                break
            unchanged += 1
        distinct = len({(r["left"], r["right"]) for r in rows})
        return {"rows": len(rows), "distinct": distinct,
                "first": rows[-1]["minute"], "last": rows[0]["minute"],
                "unchanged_minutes": unchanged,
                "frozen": unchanged >= 30}  # 整窗或最近30分钟冻结都算

    def cuts_between(self, face_id, start, end) -> list[dict]:
        """时间窗内的刀（只取刀号、时间、距离，不带 172 路读数），按时间升序。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT cut_no, cut_time, distance_m FROM cuts WHERE face_id=?"
                " AND cut_time>=? AND cut_time<=? ORDER BY cut_time, cut_no",
                (face_id, str(start), str(end))).fetchall()
        return [dict(r) for r in rows]

    def anchor_jumps_between(self, face_id, start, end) -> list[dict]:
        """时间窗内的标定跳号：at 是跳号前最后一刀的时间，from_cut→to_cut 是标定前后的刀号。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT started_at, cuts_before, cuts_after FROM opc_gaps WHERE face_id=?"
                " AND note LIKE 'operator anchor%' AND started_at>=? AND started_at<=?"
                " ORDER BY started_at, id", (face_id, str(start), str(end))).fetchall()
        return [{"at": r["started_at"], "from_cut": r["cuts_before"], "to_cut": r["cuts_after"]}
                for r in rows]

    def minute_day_count(self, face_id, start=None) -> int:
        """有效分钟数据覆盖的天数；识别模型训练门槛使用。"""
        q = "SELECT COUNT(DISTINCT substr(minute, 1, 10)) FROM opc_minutes WHERE face_id=?"
        args: list = [face_id]
        if start:
            q += " AND minute>=?"; args.append(str(start))
        with self.conn() as c:
            return int(c.execute(q, args).fetchone()[0])

    def count_confirmed_cuts(self, face_id) -> int:
        """识别模型训练可用的刀数（编号门禁已取消，= 库内全部刀数）。"""
        with self.conn() as c:
            return int(c.execute("SELECT COUNT(*) FROM cuts WHERE face_id=?",
                                 (face_id,)).fetchone()[0])

    # ---------- model_versions ----------
    def _ver_row(self, r) -> dict:
        d = dict(r)
        d["metrics"] = _loads(d["metrics"]) or {}
        d["includes_sim"] = bool(d["includes_sim"])
        return d

    def next_version(self) -> str:
        """原子分配全局版本号；多个训练子进程并发调用也不会重复。

        旧实现先查 MAX(version) 再插入，并发时会拿到同一个版本号。现在用
        counters 表在 BEGIN IMMEDIATE 内递增；首次使用从已有版本号初始化。
        训练失败时版本号会像 rejected 记录一样被消耗，不回收。
        """
        return self._next_counter_version("model_version", seed_from_versions=True)

    def next_recognizer_version(self) -> str:
        """识别模型单独编号，与预测模型 vNNNN 互不影响。"""
        return self._next_counter_version("recognizer_version", seed_from_versions=False)

    def _next_counter_version(self, name: str, *, seed_from_versions: bool) -> str:
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT value FROM counters WHERE name=?", (name,)).fetchone()
            if row is None:
                last = 0
                if seed_from_versions:
                    rows = c.execute("SELECT version FROM model_versions").fetchall()
                    nums = [int(r[0][1:]) for r in rows
                            if r[0] and str(r[0])[1:].isdigit()]
                    last = max(nums) if nums else 0
                value = last + 1
                c.execute("INSERT INTO counters(name, value) VALUES(?, ?)",
                          (name, value))
            else:
                value = int(row[0]) + 1
                c.execute("UPDATE counters SET value=? WHERE name=?",
                          (value, name))
            c.execute("COMMIT")
            return f"v{value:04d}"

    def add_version(self, version, face_id, status, mode, train_from_cut, train_to_cut, includes_sim,
                    metrics, note=None, algorithm=DEFAULT_ALGORITHM):
        with self.conn() as c:
            c.execute("INSERT INTO model_versions (version, face_id, status, mode, created_at, train_from_cut,"
                      " train_to_cut, includes_sim, metrics, note, algorithm) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (version, face_id, status, mode, now(), train_from_cut, train_to_cut, int(includes_sim),
                       _dumps(metrics), note, algorithm))

    def set_version_status(self, version, status):
        with self.conn() as c:
            c.execute("UPDATE model_versions SET status=? WHERE version=?", (status, version))

    def activate_version(self, face_id, version) -> bool:
        with self.conn() as c:
            r = c.execute("SELECT algorithm FROM model_versions WHERE version=? AND face_id=? AND status!='rejected'",
                          (version, face_id)).fetchone()
            if not r:
                return False
            alg = r[0] or DEFAULT_ALGORITHM
            # 只归档同一算法的旧 active，另一个算法的冠军不受影响
            c.execute("UPDATE model_versions SET status='archived' WHERE face_id=? AND algorithm=?"
                      " AND status='active'", (face_id, alg))
            c.execute("UPDATE model_versions SET status='active', activated_at=? WHERE version=?", (now(), version))
            return True

    def active_version(self, face_id, algorithm=DEFAULT_ALGORITHM) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM model_versions WHERE face_id=? AND algorithm=? AND status='active'",
                          (face_id, algorithm)).fetchone()
            return self._ver_row(r) if r else None

    def latest_version(self, face_id, algorithm=DEFAULT_ALGORITHM) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM model_versions WHERE face_id=? AND algorithm=? ORDER BY version DESC"
                          " LIMIT 1", (face_id, algorithm)).fetchone()
            return self._ver_row(r) if r else None

    def list_versions(self, face_id, algorithm=None) -> list[dict]:
        q, a = "SELECT * FROM model_versions WHERE face_id=?", [face_id]
        if algorithm:
            q += " AND algorithm=?"
            a.append(algorithm)
        q += " ORDER BY version DESC"
        with self.conn() as c:
            rows = c.execute(q, a).fetchall()
            return [self._ver_row(r) for r in rows]

    def delete_versions(self, versions):
        with self.conn() as c:
            c.executemany("DELETE FROM model_versions WHERE version=?", [(v,) for v in versions])

    # ---------- predictions ----------
    def save_prediction(self, face_id, target_cut, base_cut, version, values, algorithm=DEFAULT_ALGORITHM):
        with self.conn() as c:
            # 已评分的预测是“当初对该刀做的预测”，属于历史记录，不能再被覆盖：
            # 热加载与新刀接入并发时，晚到的一次重新预测会用 INSERT OR REPLACE 清掉已写入的 mae
            c.execute("INSERT INTO predictions (face_id, target_cut, algorithm, base_cut,"
                      " model_version, vals, created_at) VALUES (?,?,?,?,?,?,?)"
                      " ON CONFLICT(face_id, target_cut, algorithm) DO UPDATE SET"
                      " base_cut=excluded.base_cut, model_version=excluded.model_version,"
                      " vals=excluded.vals, created_at=excluded.created_at"
                      " WHERE predictions.mae IS NULL",
                      (face_id, int(target_cut), algorithm, int(base_cut), version,
                       _dumps(to_json_values(values)), now()))

    @staticmethod
    def _pred_row(r) -> dict:
        d = dict(r)
        d["values"] = _loads(d.pop("vals"))
        return d

    def get_prediction(self, face_id, target_cut, algorithm=DEFAULT_ALGORITHM) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM predictions WHERE face_id=? AND target_cut=? AND algorithm=?",
                          (face_id, int(target_cut), algorithm)).fetchone()
        return self._pred_row(r) if r else None

    def get_predictions(self, face_id, target_cut) -> dict[str, dict]:
        """同一目标刀下每个算法的预测，供接入评分逐个算法算 MAE。"""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM predictions WHERE face_id=? AND target_cut=?",
                             (face_id, int(target_cut))).fetchall()
        return {r["algorithm"] or DEFAULT_ALGORITHM: self._pred_row(r) for r in rows}

    def prediction_peaks(self, face_id, algorithm, from_cut, to_cut) -> dict[int, float]:
        """指定刀号区间内每次预测的峰值压力；首页迷你曲线用，一次查询取全。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT target_cut, vals FROM predictions WHERE face_id=? AND algorithm=?"
                " AND target_cut>=? AND target_cut<=?",
                (face_id, algorithm, int(from_cut), int(to_cut))).fetchall()
        out: dict[int, float] = {}
        for row in rows:
            values = _loads(row["vals"]) or []
            nums = [float(v) for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if nums:
                out[int(row["target_cut"])] = round(max(nums), 2)
        return out

    def score_prediction(self, face_id, target_cut, mae, baseline_mae, algorithm=DEFAULT_ALGORITHM):
        with self.conn() as c:
            c.execute("UPDATE predictions SET mae=?, baseline_mae=? WHERE face_id=? AND target_cut=? AND algorithm=?",
                      (mae, baseline_mae, face_id, int(target_cut), algorithm))

    def live_mae(self, face_id, n=30, algorithm=DEFAULT_ALGORITHM) -> dict:
        """最近 n 次该算法预测的实测 MAE；必须按算法过滤，否则会变成两算法混在一起的均值。"""
        with self.conn() as c:
            r = c.execute("SELECT AVG(mae), AVG(baseline_mae), COUNT(*) FROM (SELECT mae, baseline_mae FROM"
                          " predictions WHERE face_id=? AND algorithm=? AND mae IS NOT NULL"
                          " ORDER BY target_cut DESC LIMIT ?)",
                          (face_id, algorithm, n)).fetchone()
        return {"mae": r[0], "baseline_mae": r[1], "n": r[2]}

    # ---------- settings ----------
    def get_settings(self, defaults: dict) -> dict:
        with self.conn() as c:
            rows = c.execute("SELECT key, value FROM settings").fetchall()
        out = dict(defaults)
        out.update({r["key"]: json.loads(r["value"]) for r in rows if r["key"] in defaults})
        return out

    def put_settings(self, values: dict):
        with self.conn() as c:
            c.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)",
                          [(k, json.dumps(v)) for k, v in values.items()])

    def delete_setting(self, key: str):
        with self.conn() as c:
            c.execute("DELETE FROM settings WHERE key=?", (key,))

    def recognizer_active(self) -> str | None:
        """当前启用的按面识别模型版本；空表示使用内置模型。"""
        value = self.get_settings({"recognizer_active": None}).get("recognizer_active")
        return str(value) if value else None

    def set_recognizer_active(self, version: str | None) -> None:
        self.put_settings({"recognizer_active": version or None})

    # ---------- events（训练器 → 服务进程的通知队列）----------
    def add_event(self, type_, data) -> int:
        with self.conn() as c:
            rid = c.execute("INSERT INTO events (ts, type, data) VALUES (?,?,?)",
                            (now(), type_, _dumps(data))).lastrowid
            c.execute("DELETE FROM events WHERE id < (SELECT MAX(id) - 1000 FROM events)")
            return int(rid)

    def events_after(self, last_id) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM events WHERE id>? ORDER BY id", (last_id,)).fetchall()
        return [{"id": r["id"], "ts": r["ts"], "type": r["type"], "data": _loads(r["data"])} for r in rows]

    def last_event_id(self) -> int:
        with self.conn() as c:
            return int(c.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0])

    def recent_alerts(self, limit: int = 50) -> list[dict]:
        """最近的持久化告警（events.type='alert'，按时间倒序）。"""
        with self.conn() as c:
            rows = c.execute(
                "SELECT data FROM events WHERE type='alert' ORDER BY id DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        alerts = []
        for row in rows:
            data = _loads(row["data"])
            if isinstance(data, dict):
                alerts.append(data)
        return alerts
