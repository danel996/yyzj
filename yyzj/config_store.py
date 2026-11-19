"""中心配置库 `config/yyzj.db`。

只存配置、任务和进程元数据；每面业务库仍在 `var/faces/<id>/yyzj.db`。
开发阶段不迁移旧 TOML/旧表，首次启动直接建空库。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS config_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS global_config (
    section TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS faces (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    n_supports INTEGER NOT NULL,
    step_m REAL NOT NULL,
    support_spacing_m REAL,
    face_length_m REAL,
    history_xlsx TEXT NOT NULL DEFAULT '',
    history_meta TEXT,
    onboarding TEXT NOT NULL DEFAULT 'draft',
    onboarding_reason TEXT,
    algorithms TEXT,
    source TEXT NOT NULL,
    recognizer TEXT,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS face_config (
    face_id TEXT NOT NULL,
    section TEXT NOT NULL,
    data TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (face_id, section)
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    face_id TEXT NOT NULL,
    algorithm TEXT,
    mode TEXT,
    force INTEGER NOT NULL DEFAULT 0,
    params TEXT,
    status TEXT NOT NULL,
    progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    log_path TEXT,
    boot_id TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_face ON jobs(face_id, created_at DESC);
CREATE TABLE IF NOT EXISTS processes (
    kind TEXT NOT NULL,
    face_id TEXT NOT NULL DEFAULT '',
    pid INTEGER,
    status TEXT NOT NULL,
    message TEXT,
    log_path TEXT,
    started_at TEXT,
    heartbeat_at TEXT,
    PRIMARY KEY (kind, face_id)
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,
    face_id TEXT,
    detail TEXT,
    client TEXT
);
"""

ACTIVE_JOB_STATES = ("queued", "running", "cancelling")
TERMINAL_JOB_STATES = ("succeeded", "failed", "cancelled", "interrupted")


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class RevisionConflict(Exception):
    def __init__(self, current: int | None = None):
        self.current = current
        super().__init__("配置已被其他页面修改，请重新加载")


class JobConflict(Exception):
    def __init__(self, job_id: int | None = None):
        self.job_id = job_id
        super().__init__("该工作面已有排队或运行中的任务")


def default_config_db() -> Path:
    value = os.environ.get("YYZJ_CONFIG_DB")
    if value:
        return Path(value).expanduser().resolve()
    return Path(__file__).resolve().parent.parent / "config" / "yyzj.db"


class ConfigStore:
    def __init__(self, path: str | os.PathLike | None = None):
        self.path = Path(path or default_config_db()).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA foreign_keys=ON")
            self._migrate(c)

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

    def _migrate(self, c) -> None:
        version = int(c.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise RuntimeError(f"配置库版本 {version} 高于程序支持的 {SCHEMA_VERSION}")
        c.executescript(SCHEMA)
        if version < 2:
            cols = {r[1] for r in c.execute("PRAGMA table_info(faces)").fetchall()}
            additions = {
                "support_spacing_m": "REAL",
                "face_length_m": "REAL",
                "history_meta": "TEXT",
                "onboarding": "TEXT NOT NULL DEFAULT 'draft'",
                "onboarding_reason": "TEXT",
            }
            for name, ddl in additions.items():
                if name not in cols:
                    c.execute(f"ALTER TABLE faces ADD COLUMN {name} {ddl}")
        if version < SCHEMA_VERSION:
            c.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            c.execute(
                "INSERT OR REPLACE INTO config_meta(key, value) VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),),
            )
            c.execute(
                "INSERT OR IGNORE INTO config_meta(key, value) VALUES ('created_at', ?)",
                (now_text(),),
            )
        # 废弃字段：旧 faces.source 里的 advance_per_cut_m 不再参与任何计算
        for row in c.execute("SELECT id, source FROM faces").fetchall():
            try:
                source = json.loads(row["source"])
            except (TypeError, ValueError):
                continue
            if isinstance(source, dict) and "advance_per_cut_m" in source:
                source.pop("advance_per_cut_m", None)
                c.execute("UPDATE faces SET source=? WHERE id=?",
                          (json.dumps(source, ensure_ascii=False), row["id"]))
        # 识别模型改为“面启用版本 → 内置 40108”，旧 recognizer.model 路径直接丢弃。
        for row in c.execute("SELECT id, recognizer FROM faces").fetchall():
            try:
                recognizer = json.loads(row["recognizer"]) if row["recognizer"] else None
            except (TypeError, ValueError):
                continue
            if isinstance(recognizer, dict) and "model" in recognizer:
                recognizer.pop("model", None)
                c.execute("UPDATE faces SET recognizer=? WHERE id=?",
                          (json.dumps(recognizer, ensure_ascii=False), row["id"]))
                c.execute(
                    "INSERT INTO audit_log(ts, action, face_id, detail, client)"
                    " VALUES (?, 'face.migrate_recognizer', ?, ?, 'config')",
                    (now_text(), row["id"],
                     json.dumps({"removed": ["recognizer.model"]}, ensure_ascii=False)),
                )
        # 兼容更早版本的按面配置表：若 recognizer 曾写在 face_config 里，同样去掉 model。
        for row in c.execute(
                "SELECT face_id, data FROM face_config WHERE section='recognizer'").fetchall():
            try:
                data = json.loads(row["data"])
            except (TypeError, ValueError):
                continue
            if isinstance(data, dict) and "model" in data:
                data.pop("model", None)
                c.execute("UPDATE face_config SET data=? WHERE face_id=? AND section='recognizer'",
                          (json.dumps(data, ensure_ascii=False, sort_keys=True), row["face_id"]))
                c.execute(
                    "INSERT INTO audit_log(ts, action, face_id, detail, client)"
                    " VALUES (?, 'face.migrate_recognizer', ?, ?, 'config')",
                    (now_text(), row["face_id"],
                     json.dumps({"table": "face_config", "removed": ["recognizer.model"]},
                                ensure_ascii=False)),
                )

    # ---------- 全局配置 ----------
    def list_global(self) -> dict[str, dict]:
        with self.conn() as c:
            rows = c.execute("SELECT section, data, revision, updated_at FROM global_config").fetchall()
        return {
            r["section"]: {
                "data": json.loads(r["data"]),
                "revision": int(r["revision"]),
                "updated_at": r["updated_at"],
            }
            for r in rows
        }

    def get_global(self, section: str) -> dict | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT section, data, revision, updated_at FROM global_config WHERE section=?",
                (section,),
            ).fetchone()
        if row is None:
            return None
        return {"data": json.loads(row["data"]), "revision": int(row["revision"]),
                "updated_at": row["updated_at"]}

    def ensure_global_defaults(self, defaults: dict[str, dict]) -> None:
        stamp = now_text()
        with self.conn() as c:
            for section, data in defaults.items():
                c.execute(
                    "INSERT OR IGNORE INTO global_config(section, data, revision, updated_at)"
                    " VALUES (?, ?, 1, ?)",
                    (section, json.dumps(data, ensure_ascii=False, sort_keys=True), stamp),
                )

    def update_global(self, section: str, data: dict, revision: int | None = None) -> dict:
        stamp = now_text()
        with self.conn() as c:
            row = c.execute(
                "SELECT revision FROM global_config WHERE section=?", (section,)
            ).fetchone()
            if row is None:
                raise KeyError(section)
            current = int(row["revision"])
            if revision is not None and int(revision) != current:
                raise RevisionConflict(current)
            c.execute(
                "UPDATE global_config SET data=?, revision=revision+1, updated_at=? WHERE section=?",
                (json.dumps(data, ensure_ascii=False, sort_keys=True), stamp, section),
            )
            new = current + 1
        return {"data": data, "revision": new, "updated_at": stamp}

    def global_digest(self) -> str:
        items = self.list_global()
        payload = {key: value["data"] for key, value in sorted(items.items())}
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    # ---------- 工作面 ----------
    def _face_row(self, row) -> dict:
        return {
            "id": row["id"],
            "name": row["name"],
            "n_supports": int(row["n_supports"]),
            "step_m": float(row["step_m"]),
            "support_spacing_m": (float(row["support_spacing_m"])
                                  if row["support_spacing_m"] is not None else None),
            "face_length_m": (float(row["face_length_m"])
                              if row["face_length_m"] is not None else None),
            "history_xlsx": row["history_xlsx"] or "",
            "history_meta": json.loads(row["history_meta"]) if row["history_meta"] else {},
            "onboarding": row["onboarding"] or "draft",
            "onboarding_reason": row["onboarding_reason"] or "",
            "algorithms": json.loads(row["algorithms"]) if row["algorithms"] else None,
            "source": json.loads(row["source"]),
            "recognizer": json.loads(row["recognizer"]) if row["recognizer"] else None,
            "revision": int(row["revision"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_faces(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM faces ORDER BY id").fetchall()
        return [self._face_row(r) for r in rows]

    def get_face(self, face_id: str) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM faces WHERE id=?", (face_id,)).fetchone()
        return self._face_row(row) if row else None

    def next_face_id(self) -> str:
        """生成 `face-0001` 形式的唯一 id；用户不需要填写。"""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT value FROM config_meta WHERE key='face_seq'"
            ).fetchone()
            seq = int(row["value"]) + 1 if row else 1
            while c.execute("SELECT 1 FROM faces WHERE id=?",
                            (f"face-{seq:04d}",)).fetchone():
                seq += 1
            c.execute(
                "INSERT OR REPLACE INTO config_meta(key, value) VALUES ('face_seq', ?)",
                (str(seq),),
            )
            c.execute("COMMIT")
        return f"face-{seq:04d}"

    def create_face(self, data: dict) -> dict:
        data = dict(data)
        if not data.get("id"):
            data["id"] = self.next_face_id()
        stamp = now_text()
        spacing = data.get("support_spacing_m")
        length = data.get("face_length_m")
        history_meta = data.get("history_meta")
        with self.conn() as c:
            c.execute(
                "INSERT INTO faces(id, name, n_supports, step_m, support_spacing_m, face_length_m,"
                " history_xlsx, history_meta, onboarding, onboarding_reason, algorithms,"
                " source, recognizer, revision, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (
                    data["id"], data.get("name") or data["id"], int(data["n_supports"]),
                    float(data["step_m"]),
                    float(spacing) if spacing not in (None, "") else None,
                    float(length) if length not in (None, "") else None,
                    data.get("history_xlsx") or "",
                    json.dumps(history_meta, ensure_ascii=False) if isinstance(history_meta, dict) else None,
                    data.get("onboarding") or "draft",
                    data.get("onboarding_reason") or "",
                    json.dumps(data.get("algorithms"), ensure_ascii=False) if data.get("algorithms") else None,
                    json.dumps(data["source"], ensure_ascii=False),
                    json.dumps(data["recognizer"], ensure_ascii=False) if data.get("recognizer") else None,
                    stamp, stamp,
                ),
            )
        created = self.get_face(data["id"])
        assert created is not None
        return created

    def update_face(self, face_id: str, data: dict, revision: int | None = None) -> dict:
        stamp = now_text()
        spacing = data.get("support_spacing_m")
        length = data.get("face_length_m")
        history_meta = data.get("history_meta")
        with self.conn() as c:
            row = c.execute("SELECT revision, onboarding, onboarding_reason, history_meta"
                            " FROM faces WHERE id=?", (face_id,)).fetchone()
            if row is None:
                raise KeyError(face_id)
            current = int(row["revision"])
            if revision is not None and int(revision) != current:
                raise RevisionConflict(current)
            onboarding = data.get("onboarding") or row["onboarding"] or "draft"
            onboarding_reason = (data.get("onboarding_reason")
                                 if data.get("onboarding_reason") is not None
                                 else (row["onboarding_reason"] or ""))
            if isinstance(history_meta, dict):
                history_meta_json = json.dumps(history_meta, ensure_ascii=False)
            else:
                history_meta_json = row["history_meta"]
            c.execute(
                "UPDATE faces SET name=?, n_supports=?, step_m=?, support_spacing_m=?, face_length_m=?,"
                " history_xlsx=?, history_meta=?, onboarding=?, onboarding_reason=?,"
                " algorithms=?, source=?, recognizer=?, revision=revision+1, updated_at=?"
                " WHERE id=?",
                (
                    data.get("name") or face_id, int(data["n_supports"]), float(data["step_m"]),
                    float(spacing) if spacing not in (None, "") else None,
                    float(length) if length not in (None, "") else None,
                    data.get("history_xlsx") or "",
                    history_meta_json,
                    onboarding,
                    onboarding_reason,
                    json.dumps(data.get("algorithms"), ensure_ascii=False) if data.get("algorithms") else None,
                    json.dumps(data["source"], ensure_ascii=False),
                    json.dumps(data["recognizer"], ensure_ascii=False) if data.get("recognizer") else None,
                    stamp, face_id,
                ),
            )
        updated = self.get_face(face_id)
        assert updated is not None
        return updated

    def set_onboarding(self, face_id: str, status: str, reason: str | None = None) -> dict:
        stamp = now_text()
        with self.conn() as c:
            cur = c.execute(
                "UPDATE faces SET onboarding=?, onboarding_reason=?, updated_at=? WHERE id=?",
                (status, reason or "", stamp, face_id),
            )
            if cur.rowcount != 1:
                raise KeyError(face_id)
        row = self.get_face(face_id)
        assert row is not None
        return row

    def set_history_meta(self, face_id: str, meta: dict) -> dict:
        stamp = now_text()
        with self.conn() as c:
            cur = c.execute(
                "UPDATE faces SET history_meta=?, updated_at=? WHERE id=?",
                (json.dumps(meta, ensure_ascii=False), stamp, face_id),
            )
            if cur.rowcount != 1:
                raise KeyError(face_id)
        row = self.get_face(face_id)
        assert row is not None
        return row

    def set_history_source(self, face_id: str, filename: str) -> dict:
        """记录最近一次历史导入的来源文件名（仅展示/追溯，不参与任何判定）。"""
        stamp = now_text()
        with self.conn() as c:
            cur = c.execute(
                "UPDATE faces SET history_xlsx=?, updated_at=? WHERE id=?",
                (Path(filename).name if filename else "", stamp, face_id),
            )
            if cur.rowcount != 1:
                raise KeyError(face_id)
        row = self.get_face(face_id)
        assert row is not None
        return row

    # ---------- 按面算法配置 ----------
    def list_face_config(self, face_id: str) -> dict[str, dict]:
        with self.conn() as c:
            rows = c.execute(
                "SELECT section, data FROM face_config WHERE face_id=? ORDER BY section",
                (face_id,),
            ).fetchall()
        return {r["section"]: json.loads(r["data"]) for r in rows}

    def get_face_config(self, face_id: str, section: str) -> dict | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT data, revision, updated_at FROM face_config WHERE face_id=? AND section=?",
                (face_id, section),
            ).fetchone()
        if row is None:
            return None
        return {"data": json.loads(row["data"]), "revision": int(row["revision"]),
                "updated_at": row["updated_at"]}

    def update_face_config(self, face_id: str, section: str, data: dict,
                           revision: int | None = None) -> dict:
        stamp = now_text()
        with self.conn() as c:
            row = c.execute(
                "SELECT revision FROM face_config WHERE face_id=? AND section=?",
                (face_id, section),
            ).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO face_config(face_id, section, data, revision, updated_at)"
                    " VALUES (?, ?, ?, 1, ?)",
                    (face_id, section, json.dumps(data, ensure_ascii=False, sort_keys=True), stamp),
                )
                new = 1
            else:
                current = int(row["revision"])
                if revision is not None and int(revision) != current:
                    raise RevisionConflict(current)
                c.execute(
                    "UPDATE face_config SET data=?, revision=revision+1, updated_at=?"
                    " WHERE face_id=? AND section=?",
                    (json.dumps(data, ensure_ascii=False, sort_keys=True), stamp, face_id, section),
                )
                new = current + 1
        return {"data": data, "revision": new, "updated_at": stamp}

    def delete_face_config(self, face_id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM face_config WHERE face_id=?", (face_id,))

    def delete_face(self, face_id: str) -> bool:
        with self.conn() as c:
            cur = c.execute("DELETE FROM faces WHERE id=?", (face_id,))
            if cur.rowcount == 1:
                c.execute("DELETE FROM face_config WHERE face_id=?", (face_id,))
            return cur.rowcount == 1

    def job_ids(self) -> set[int]:
        with self.conn() as c:
            return {int(r[0]) for r in c.execute("SELECT id FROM jobs").fetchall()}

    def prune_jobs(self, before_ts: float, keep_latest: int = 50) -> list[dict]:
        """删除已结束、结束时间早于 before_ts（unix 秒）且不在最近 keep_latest 个之内的任务记录。"""
        cutoff = datetime.fromtimestamp(before_ts).strftime("%Y-%m-%d %H:%M:%S")
        marks = ",".join("?" * len(TERMINAL_JOB_STATES))
        with self.conn() as c:
            keep = {int(r[0]) for r in c.execute(
                "SELECT id FROM jobs ORDER BY id DESC LIMIT ?", (max(0, int(keep_latest)),)).fetchall()}
            rows = [self._job_row(r) for r in c.execute(
                f"SELECT * FROM jobs WHERE status IN ({marks}) AND finished_at IS NOT NULL"
                " AND finished_at < ?", (*TERMINAL_JOB_STATES, cutoff)).fetchall()]
            rows = [r for r in rows if r["id"] not in keep]
            c.executemany("DELETE FROM jobs WHERE id=?", [(r["id"],) for r in rows])
        return rows

    def delete_jobs_for_face(self, face_id: str) -> list[dict]:
        """删除该面的任务记录，返回被删除的记录（调用方据此清理日志文件）。"""
        with self.conn() as c:
            rows = [self._job_row(r) for r in c.execute(
                "SELECT * FROM jobs WHERE face_id=?", (face_id,)).fetchall()]
            c.execute("DELETE FROM jobs WHERE face_id=?", (face_id,))
        return rows

    # ---------- 任务 ----------
    def _job_row(self, row) -> dict:
        return {
            "id": int(row["id"]), "kind": row["kind"], "face_id": row["face_id"],
            "algorithm": row["algorithm"], "mode": row["mode"], "force": bool(row["force"]),
            "params": json.loads(row["params"]) if row["params"] else {},
            "status": row["status"], "progress": float(row["progress"]),
            "message": row["message"], "log_path": row["log_path"], "boot_id": row["boot_id"],
            "cancel_requested": bool(row["cancel_requested"]),
            "created_at": row["created_at"], "started_at": row["started_at"],
            "finished_at": row["finished_at"],
        }

    def active_job(self, face_id: str) -> dict | None:
        placeholders = ",".join("?" * len(ACTIVE_JOB_STATES))
        with self.conn() as c:
            row = c.execute(
                f"SELECT * FROM jobs WHERE face_id=? AND status IN ({placeholders})"
                " ORDER BY id DESC LIMIT 1",
                (face_id, *ACTIVE_JOB_STATES),
            ).fetchone()
        return self._job_row(row) if row else None

    def create_job(self, kind: str, face_id: str, *, algorithm: str | None = None,
                   mode: str | None = None, force: bool = False,
                   params: dict | None = None, log_path: str | None = None) -> dict:
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            placeholders = ",".join("?" * len(ACTIVE_JOB_STATES))
            row = c.execute(
                f"SELECT id FROM jobs WHERE face_id=? AND status IN ({placeholders})"
                " ORDER BY id DESC LIMIT 1",
                (face_id, *ACTIVE_JOB_STATES),
            ).fetchone()
            if row is not None:
                c.execute("COMMIT")
                raise JobConflict(int(row["id"]))
            cur = c.execute(
                "INSERT INTO jobs(kind, face_id, algorithm, mode, force, params, status,"
                " progress, message, log_path, created_at) VALUES (?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)",
                (kind, face_id, algorithm, mode, 1 if force else 0,
                 json.dumps(params or {}, ensure_ascii=False), "已排队", log_path, now_text()),
            )
            job_id = int(cur.lastrowid)
            c.execute("COMMIT")
        job = self.get_job(job_id)
        assert job is not None
        return job

    def get_job(self, job_id: int) -> dict | None:
        with self.conn() as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (int(job_id),)).fetchone()
        return self._job_row(row) if row else None

    def list_jobs(self, face_id: str | None = None, kind: str | None = None,
                  status: str | None = None, limit: int = 100) -> list[dict]:
        q = "SELECT * FROM jobs WHERE 1=1"
        args: list = []
        if face_id:
            q += " AND face_id=?"; args.append(face_id)
        if kind:
            q += " AND kind=?"; args.append(kind)
        if status:
            q += " AND status=?"; args.append(status)
        q += " ORDER BY id DESC LIMIT ?"; args.append(int(limit))
        with self.conn() as c:
            rows = c.execute(q, args).fetchall()
        return [self._job_row(r) for r in rows]

    def next_queued_job(self) -> dict | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM jobs WHERE status='queued' ORDER BY id LIMIT 1"
            ).fetchone()
        return self._job_row(row) if row else None

    def claim_next_job(self, boot_id: str = "") -> dict | None:
        """原子领取下一个排队任务；多个调度线程不会拿到同一个 job。"""
        with self.conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT id FROM jobs WHERE status='queued' ORDER BY id LIMIT 1"
            ).fetchone()
            if row is None:
                c.execute("COMMIT")
                return None
            job_id = int(row["id"])
            cur = c.execute(
                "UPDATE jobs SET status='running', started_at=?, boot_id=?, message=?"
                " WHERE id=? AND status='queued'",
                (now_text(), boot_id, "开始执行", job_id),
            )
            c.execute("COMMIT")
            if cur.rowcount != 1:
                return None
        return self.get_job(job_id)

    def update_job(self, job_id: int, **changes) -> dict:
        allowed = {"status", "progress", "message", "log_path", "boot_id",
                   "started_at", "finished_at", "cancel_requested", "algorithm", "mode",
                   "params"}
        sets, args = [], []
        for key, value in changes.items():
            if key not in allowed:
                continue
            if key == "params" and value is not None:
                value = json.dumps(value, ensure_ascii=False)
            sets.append(f"{key}=?")
            args.append(value)
        if sets:
            args.append(int(job_id))
            with self.conn() as c:
                c.execute(f"UPDATE jobs SET {', '.join(sets)} WHERE id=?", args)
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        return job

    def cancel_job(self, job_id: int) -> dict:
        job = self.get_job(job_id)
        if job is None:
            raise KeyError(job_id)
        if job["status"] in TERMINAL_JOB_STATES:
            return job
        status = "cancelling" if job["status"] == "running" else "cancelled"
        return self.update_job(job_id, cancel_requested=1, status=status,
                               finished_at=now_text() if status == "cancelled" else None,
                               message="已请求取消" if status == "cancelling" else "已取消")

    def mark_stale_jobs(self, boot_id: str) -> int:
        with self.conn() as c:
            cur = c.execute(
                "UPDATE jobs SET status='interrupted', finished_at=?, message=?"
                " WHERE status IN ('running', 'cancelling') AND (boot_id IS NULL OR boot_id<>?)",
                (now_text(), "serve 重启，任务已中断", boot_id),
            )
            return cur.rowcount

    # ---------- 进程 ----------
    def _process_row(self, row) -> dict:
        return {
            "kind": row["kind"], "face_id": row["face_id"], "pid": row["pid"],
            "status": row["status"], "message": row["message"], "log_path": row["log_path"],
            "started_at": row["started_at"], "heartbeat_at": row["heartbeat_at"],
        }

    def upsert_process(self, kind: str, face_id: str = "", **changes) -> dict:
        with self.conn() as c:
            c.execute(
                "INSERT INTO processes(kind, face_id, pid, status, message, log_path,"
                " started_at, heartbeat_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(kind, face_id) DO UPDATE SET pid=excluded.pid,"
                " status=excluded.status, message=excluded.message,"
                " log_path=COALESCE(excluded.log_path, processes.log_path),"
                " started_at=COALESCE(processes.started_at, excluded.started_at),"
                " heartbeat_at=excluded.heartbeat_at",
                (
                    kind, face_id, changes.get("pid"), changes.get("status") or "stopped",
                    changes.get("message"), changes.get("log_path"),
                    changes.get("started_at") or now_text(),
                    changes.get("heartbeat_at") or now_text(),
                ),
            )
        row = self.get_process(kind, face_id)
        assert row is not None
        return row

    def get_process(self, kind: str, face_id: str = "") -> dict | None:
        with self.conn() as c:
            row = c.execute(
                "SELECT * FROM processes WHERE kind=? AND face_id=?", (kind, face_id)
            ).fetchone()
        return self._process_row(row) if row else None

    def list_processes(self) -> list[dict]:
        with self.conn() as c:
            rows = c.execute("SELECT * FROM processes ORDER BY kind, face_id").fetchall()
        return [self._process_row(r) for r in rows]

    def delete_process(self, kind: str, face_id: str = "") -> None:
        with self.conn() as c:
            c.execute("DELETE FROM processes WHERE kind=? AND face_id=?", (kind, face_id))

    # ---------- 审计 ----------
    def audit(self, action: str, face_id: str | None = None,
              detail: dict | None = None, client: str | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO audit_log(ts, action, face_id, detail, client) VALUES (?, ?, ?, ?, ?)",
                (now_text(), action, face_id,
                 json.dumps(detail or {}, ensure_ascii=False), client),
            )
