"""本地库 var/yyzj.db（SQLite WAL），服务进程与训练器共享。

cuts.status: pending | approved | auto_approved | rejected
model_versions.status: active | candidate | archived | rejected
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

APPROVED = ("approved", "auto_approved")

SCHEMA = """
CREATE TABLE IF NOT EXISTS cuts (
    face_id TEXT NOT NULL, cut_no INTEGER NOT NULL, distance_m REAL, cut_time TEXT,
    vals TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL, qc TEXT,
    excluded TEXT, reviewer TEXT, reviewed_at TEXT, reason TEXT, ingested_at TEXT,
    PRIMARY KEY (face_id, cut_no)
);
CREATE INDEX IF NOT EXISTS ix_cuts_status ON cuts(face_id, status);
CREATE TABLE IF NOT EXISTS model_versions (
    version TEXT PRIMARY KEY, face_id TEXT, status TEXT, mode TEXT, created_at TEXT,
    activated_at TEXT, train_from_cut INTEGER, train_to_cut INTEGER, includes_sim INTEGER,
    metrics TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    face_id TEXT, target_cut INTEGER, base_cut INTEGER, model_version TEXT, vals TEXT,
    created_at TEXT, mae REAL, baseline_mae REAL, PRIMARY KEY (face_id, target_cut)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS train_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT, requested_by TEXT,
    requested_at TEXT, started_at TEXT, finished_at TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, type TEXT, data TEXT
);
"""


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

    # ---------- cuts ----------
    def _cut_row(self, r) -> dict:
        d = dict(r)
        d["values"] = _loads(d.pop("vals"))
        d["qc"] = _loads(d["qc"])
        d["excluded"] = _loads(d["excluded"]) or []
        return d

    def insert_cut(self, face_id, cut_no, distance_m, cut_time, values, source, status, qc, excluded=None) -> bool:
        """excluded: 质检自动剔除的支架号，入库即视为无效（不参与训练/推理目标）。"""
        with self.conn() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO cuts (face_id, cut_no, distance_m, cut_time, vals, source, status, qc,"
                " excluded, ingested_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (face_id, int(cut_no), distance_m, cut_time, _dumps(to_json_values(values)), source, status,
                 _dumps(qc), _dumps(sorted(set(excluded or []))), now()))
            return cur.rowcount == 1

    def max_cut(self, face_id) -> int:
        with self.conn() as c:
            r = c.execute("SELECT MAX(cut_no) FROM cuts WHERE face_id=?", (face_id,)).fetchone()
            return int(r[0]) if r[0] is not None else 0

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

    # ---------- model_versions ----------
    def _ver_row(self, r) -> dict:
        d = dict(r)
        d["metrics"] = _loads(d["metrics"]) or {}
        d["includes_sim"] = bool(d["includes_sim"])
        return d

    def next_version(self) -> str:
        with self.conn() as c:
            rows = c.execute("SELECT version FROM model_versions").fetchall()
        nums = [int(r[0][1:]) for r in rows if r[0][1:].isdigit()]
        return f"v{(max(nums) + 1) if nums else 1:04d}"

    def add_version(self, version, face_id, status, mode, train_from_cut, train_to_cut, includes_sim,
                    metrics, note=None):
        with self.conn() as c:
            c.execute("INSERT INTO model_versions (version, face_id, status, mode, created_at, train_from_cut,"
                      " train_to_cut, includes_sim, metrics, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (version, face_id, status, mode, now(), train_from_cut, train_to_cut, int(includes_sim),
                       _dumps(metrics), note))

    def set_version_status(self, version, status):
        with self.conn() as c:
            c.execute("UPDATE model_versions SET status=? WHERE version=?", (status, version))

    def activate_version(self, face_id, version) -> bool:
        with self.conn() as c:
            if not c.execute("SELECT 1 FROM model_versions WHERE version=? AND face_id=? AND status!='rejected'",
                             (version, face_id)).fetchone():
                return False
            c.execute("UPDATE model_versions SET status='archived' WHERE face_id=? AND status='active'", (face_id,))
            c.execute("UPDATE model_versions SET status='active', activated_at=? WHERE version=?", (now(), version))
            return True

    def active_version(self, face_id) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM model_versions WHERE face_id=? AND status='active'", (face_id,)).fetchone()
            return self._ver_row(r) if r else None

    def latest_version(self, face_id) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM model_versions WHERE face_id=? ORDER BY version DESC LIMIT 1",
                          (face_id,)).fetchone()
            return self._ver_row(r) if r else None

    def list_versions(self, face_id) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM model_versions WHERE face_id=? ORDER BY version DESC", (face_id,))
            return [self._ver_row(r) for r in rows.fetchall()]

    def delete_versions(self, versions):
        with self.conn() as c:
            c.executemany("DELETE FROM model_versions WHERE version=?", [(v,) for v in versions])

    # ---------- predictions ----------
    def save_prediction(self, face_id, target_cut, base_cut, version, values):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO predictions (face_id, target_cut, base_cut, model_version, vals,"
                      " created_at) VALUES (?,?,?,?,?,?)",
                      (face_id, int(target_cut), int(base_cut), version, _dumps(to_json_values(values)), now()))

    def get_prediction(self, face_id, target_cut) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM predictions WHERE face_id=? AND target_cut=?",
                          (face_id, int(target_cut))).fetchone()
        if not r:
            return None
        d = dict(r)
        d["values"] = _loads(d.pop("vals"))
        return d

    def score_prediction(self, face_id, target_cut, mae, baseline_mae):
        with self.conn() as c:
            c.execute("UPDATE predictions SET mae=?, baseline_mae=? WHERE face_id=? AND target_cut=?",
                      (mae, baseline_mae, face_id, int(target_cut)))

    def live_mae(self, face_id, n=30) -> dict:
        with self.conn() as c:
            r = c.execute("SELECT AVG(mae), AVG(baseline_mae), COUNT(*) FROM (SELECT mae, baseline_mae FROM"
                          " predictions WHERE face_id=? AND mae IS NOT NULL ORDER BY target_cut DESC LIMIT ?)",
                          (face_id, n)).fetchone()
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

    # ---------- train_requests ----------
    def add_train_request(self, mode, requested_by) -> int:
        with self.conn() as c:
            return c.execute("INSERT INTO train_requests (mode, status, requested_by, requested_at) VALUES"
                             " (?, 'queued', ?, ?)", (mode, requested_by, now())).lastrowid

    def next_train_request(self) -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM train_requests WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            return dict(r) if r else None

    def update_train_request(self, rid, status, message=None):
        col = "started_at" if status == "running" else "finished_at"
        with self.conn() as c:
            c.execute(f"UPDATE train_requests SET status=?, message=?, {col}=? WHERE id=?",
                      (status, message, now(), rid))

    def list_train_requests(self, limit=20) -> list[dict]:
        with self.conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM train_requests ORDER BY id DESC LIMIT ?",
                                               (limit,)).fetchall()]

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
