"""本地库 var/yyzj.db（SQLite WAL），服务进程与训练器共享。

cuts.status: pending | approved | auto_approved | rejected
model_versions.status: active | candidate | archived | rejected
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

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
    metrics TEXT, note TEXT, algorithm TEXT NOT NULL DEFAULT 'rf_lstm'
);
CREATE TABLE IF NOT EXISTS predictions (
    face_id TEXT, target_cut INTEGER, algorithm TEXT NOT NULL DEFAULT 'rf_lstm',
    base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT, mae REAL, baseline_mae REAL,
    PRIMARY KEY (face_id, target_cut, algorithm)
);
CREATE INDEX IF NOT EXISTS ix_predictions_alg ON predictions(face_id, algorithm, target_cut DESC);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS train_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT, status TEXT, requested_by TEXT,
    algorithm TEXT NOT NULL DEFAULT 'rf_lstm',
    requested_at TEXT, started_at TEXT, finished_at TEXT, message TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, type TEXT, data TEXT
);
-- 5 分钟双通道数据（pb_hgb）；vals 为该时刻 172 架压力（JSON），channel 为 A/B
CREATE TABLE IF NOT EXISTS p5 (
    face_id TEXT, ts TEXT, channel TEXT, vals TEXT, source TEXT, created_at TEXT,
    PRIMARY KEY (face_id, ts, channel)
);
CREATE INDEX IF NOT EXISTS ix_p5_ts ON p5(face_id, ts);
-- p5 的写入版本号：每次 upsert 自增，供读取端判断缓存是否失效（含其他进程的写入）
CREATE TABLE IF NOT EXISTS p5_meta (
    face_id TEXT PRIMARY KEY, seq INTEGER NOT NULL DEFAULT 0
);
"""

# 旧库（algorithm 维度上线前）的 predictions 主键是 (face_id, target_cut)，
# 只加列会让两个算法预测同一刀撞主键；SQLite 不能 ALTER PRIMARY KEY，只能重建。
# 迁移必须在单个事务里完成：executescript 会逐条自动提交，中途中断会丢 4300+ 条记录。
CREATE_PREDICTIONS_V2 = """
CREATE TABLE predictions_v2 (
    face_id TEXT, target_cut INTEGER, algorithm TEXT NOT NULL DEFAULT 'rf_lstm',
    base_cut INTEGER, model_version TEXT, vals TEXT, created_at TEXT,
    mae REAL, baseline_mae REAL,
    PRIMARY KEY (face_id, target_cut, algorithm)
)
"""
COPY_PREDICTIONS_V2 = """
INSERT INTO predictions_v2 (face_id, target_cut, algorithm, base_cut, model_version,
                            vals, created_at, mae, baseline_mae)
    SELECT face_id, target_cut, 'rf_lstm', base_cut, model_version,
           vals, created_at, mae, baseline_mae FROM predictions
"""
PREDICTIONS_INDEX = ("CREATE INDEX IF NOT EXISTS ix_predictions_alg"
                     " ON predictions(face_id, algorithm, target_cut DESC)")


def _columns(c, table: str) -> set[str]:
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}


def _backup_predictions(c, db_path: Path) -> Path | None:
    """迁移前备份整个库（VACUUM INTO）；失败时退化为表级备份，保证可人工恢复。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = Path(f"{db_path}.bak-{stamp}")
    try:
        c.execute("VACUUM INTO ?", (str(target),))
        return target
    except sqlite3.Error:
        c.execute("CREATE TABLE IF NOT EXISTS predictions_backup AS SELECT * FROM predictions")
        return None


def _migrate(c, db_path: Path) -> None:
    """把旧库补到算法维度；新库（表还不存在）直接跳过。"""
    cols = _columns(c, "predictions")
    if cols and "algorithm" not in cols:
        _backup_predictions(c, db_path)
        c.commit()
        prev_level = c.isolation_level
        c.isolation_level = None          # 手动控制事务，避免隐式提交
        try:
            c.execute("BEGIN IMMEDIATE")  # 写锁同时挡住 serve / trainer 并发迁移
            c.execute("DROP TABLE IF EXISTS predictions_v2")
            c.execute(CREATE_PREDICTIONS_V2)
            c.execute(COPY_PREDICTIONS_V2)
            c.execute("DROP TABLE predictions")
            c.execute("ALTER TABLE predictions_v2 RENAME TO predictions")
            c.execute(PREDICTIONS_INDEX)
            c.execute("COMMIT")
        except Exception:
            try:
                c.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            c.isolation_level = prev_level
    for table in ("model_versions", "train_requests"):
        cols = _columns(c, table)
        if cols and "algorithm" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN algorithm TEXT NOT NULL DEFAULT 'rf_lstm'")


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# 5 分钟数据重采样后的行数上限：防止时刻列损坏时一次性展开成超大矩阵
P5_MAX_ROWS = 300_000


def _time_mask(times: np.ndarray, since=None, until=None) -> np.ndarray:
    """时间轴上的 [since, until] 闭区间掩码。"""
    m = np.ones(len(times), dtype=bool)
    if since is not None:
        m &= times >= np.datetime64(pd.Timestamp(since))
    if until is not None:
        m &= times <= np.datetime64(pd.Timestamp(until))
    return m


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
        self._p5_cache: dict = {}
        self._p5_lock = threading.Lock()
        with self.conn() as c:
            c.execute("PRAGMA journal_mode=WAL")
            # 先迁移已有库（旧 predictions 需要重建主键），再跑 SCHEMA 建表/索引
            _migrate(c, self.path)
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

    # ---------- p5（5 分钟双通道） ----------
    def upsert_p5(self, face_id, rows, source="remote") -> int:
        """写入 5 分钟行，幂等：同一 (ts, channel) 覆盖。rows: [{ts, channel, values}]。"""
        rows = list(rows)
        if not rows:
            return 0
        payload = [(face_id, str(r["ts"]), str(r["channel"]), _dumps(to_json_values(r["values"])), source, now())
                   for r in rows]
        with self.conn() as c:
            c.executemany("INSERT OR REPLACE INTO p5 (face_id, ts, channel, vals, source, created_at)"
                          " VALUES (?,?,?,?,?,?)", payload)
            # 写入版本号：读取端（可能在其他进程）据此判断矩阵缓存是否失效
            c.execute("INSERT INTO p5_meta (face_id, seq) VALUES (?, 1)"
                      " ON CONFLICT(face_id) DO UPDATE SET seq = p5_meta.seq + 1", (face_id,))
        with self._p5_lock:
            self._p5_cache.clear()
        return len(payload)

    def p5_last_ts(self, face_id) -> str | None:
        with self.conn() as c:
            r = c.execute("SELECT MAX(ts) FROM p5 WHERE face_id=?", (face_id,)).fetchone()
        return r[0] if r and r[0] else None

    def p5_stats(self, face_id) -> dict:
        with self.conn() as c:
            rows = c.execute("SELECT channel, COUNT(*), MIN(ts), MAX(ts) FROM p5 WHERE face_id=?"
                             " GROUP BY channel", (face_id,)).fetchall()
        ch = {r[0]: {"rows": int(r[1]), "first_ts": r[2], "last_ts": r[3]} for r in rows}
        return {"rows": sum(v["rows"] for v in ch.values()),
                "first_ts": min((v["first_ts"] for v in ch.values() if v["first_ts"]), default=None),
                "last_ts": max((v["last_ts"] for v in ch.values() if v["last_ts"]), default=None),
                "channels": ch}

    def _p5_signature(self, face_id, channels) -> tuple:
        """p5 数据的版本指纹：写入序号 + 行数 + 最大时刻 + 最大写入时间。"""
        channels = tuple(channels)
        q = ("SELECT COUNT(*), MAX(ts), MAX(created_at) FROM p5 WHERE face_id=? AND channel IN ("
             + ",".join("?" * len(channels)) + ")")
        with self.conn() as c:
            stats = tuple(c.execute(q, (face_id, *channels)).fetchone())
            seq = c.execute("SELECT seq FROM p5_meta WHERE face_id=?", (face_id,)).fetchone()
        return (int(seq[0]) if seq else 0, *stats)

    def p5_cut_starts(self, face_id) -> np.ndarray:
        """从 5 分钟数据识别出的刀起点时刻（datetime64 升序）。

        用于把推理锚点对齐到训练的「下一刀起点」：预测第 base_cut+1 刀时，只取
        该起点之前的数据（不含起点那一行），与 `build_dataset` 的 `s1 - 1` 一致。
        识别规则复用 pb_hgb/zhijia_forecast.detect_advances；识别不出时返回空数组，
        调用方退化为「用截至此刻的全部数据」。
        """
        key = (face_id, "cut_starts")
        sig = self._p5_signature(face_id, ("A", "B"))
        with self._p5_lock:
            hit = self._p5_cache.get(key)
        if hit is not None and hit[0] == sig:
            return hit[1]
        times, A, B = self.p5_pair(face_id)
        if A is None or B is None or len(times) < 10:
            starts = np.array([], dtype="datetime64[ns]")
        else:
            from pb_hgb import zhijia_5min as z5
            from pb_hgb import zhijia_forecast as zf

            adv = zf.detect_advances(z5._clean(A), z5._clean(B))
            counts = np.median(np.cumsum(adv, axis=0)[:, zf._mid(A.shape[1])], axis=1)
            kt = np.floor(counts).astype(int)
            idx = np.r_[0, np.flatnonzero(np.diff(kt)) + 1]
            idx = idx[kt[idx] >= 1]
            starts = times[idx]
        with self._p5_lock:
            self._p5_cache[key] = (sig, starts)
        return starts

    def _p5_load(self, face_id, channels) -> tuple[np.ndarray, dict]:
        """读若干通道并重采样到严格的 5 分钟网格（缺行补 NaN）。

        缓存键见 `_p5_signature`：只按 MAX(ts) 会漏掉“补录更早时刻”和
        “同一时刻重写数值”这类不推进最大时间戳的写入（可能是另一个进程写的）。
        """
        channels = tuple(channels)
        key = (face_id, channels)
        sig = self._p5_signature(face_id, channels)
        with self._p5_lock:
            hit = self._p5_cache.get(key)
        if hit is not None and hit[0] == sig:
            return hit[1], hit[2]
        q_rows = ("SELECT ts, channel, vals FROM p5 WHERE face_id=? AND channel IN ("
                  + ",".join("?" * len(channels)) + ") ORDER BY ts")
        with self.conn() as c:
            rows = c.execute(q_rows, (face_id, *channels)).fetchall()
        if not rows:
            return np.array([], dtype="datetime64[ns]"), {}
        series: dict[str, list] = {}
        for r in rows:
            series.setdefault(r["channel"], []).append((r["ts"], _loads(r["vals"]) or []))
        stamps = [ts for items in series.values() for ts, _ in items]
        grid = pd.date_range(pd.to_datetime(min(stamps)), pd.to_datetime(max(stamps)), freq="5min")
        if len(grid) > P5_MAX_ROWS:
            raise RuntimeError(f"5 分钟数据时间跨度异常：{len(grid)} 个时刻，请检查 p5 表的时刻列")
        labels = {ts: i for i, ts in enumerate(grid.strftime("%Y-%m-%d %H:%M:%S"))}
        width = max((len(v) for items in series.values() for _, v in items), default=0)
        out = {}
        for ch, items in series.items():
            arr = np.full((len(grid), width), np.nan)
            for ts, vals in items:
                i = labels.get(ts)
                if i is None:
                    continue
                v = np.array([np.nan if x is None else float(x) for x in vals], dtype=float)
                arr[i, :len(v)] = v
            out[ch] = arr
        times = grid.values
        with self._p5_lock:
            self._p5_cache[key] = (sig, times, out)
        return times, out

    def p5_matrix(self, face_id, channel, since=None, until=None) -> tuple[np.ndarray, np.ndarray]:
        """单通道 5 分钟矩阵：(times, values[时刻数, 支架数])；缺行按 NaN 补齐。"""
        times, out = self._p5_load(face_id, (channel,))
        arr = out.get(channel)
        if arr is None:
            return times, np.empty((0, 0))
        m = _time_mask(times, since, until)
        return times[m], arr[m]

    def p5_pair(self, face_id, since=None, until=None, channels=("A", "B")) -> tuple[np.ndarray, ...]:
        """A/B 双通道共用一条 5 分钟时间轴：(times, A, B)。

        只有一个通道有数据时，缺的通道用另一通道的宽度填 NaN（不能返回宽度 0，
        否则调用方会报“形状必须相同”，掩盖真正原因）；两个通道都没有时返回
        (times, None, None)，由调用方给出“缺 5 分钟数据”的文案。
        """
        times, out = self._p5_load(face_id, channels)
        m = _time_mask(times, since, until)
        sel = times[m]
        if not out:
            return (sel, *([None] * len(channels)))
        width = max((arr.shape[1] for arr in out.values()), default=0)
        arrays = []
        for ch in channels:
            arr = out.get(ch)
            arrays.append(np.full((len(sel), width), np.nan) if arr is None else arr[m])
        return (sel, *arrays)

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
                    metrics, note=None, algorithm="rf_lstm"):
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
            alg = r[0] or "rf_lstm"
            # 只归档同一算法的旧 active，另一个算法的冠军不受影响
            c.execute("UPDATE model_versions SET status='archived' WHERE face_id=? AND algorithm=?"
                      " AND status='active'", (face_id, alg))
            c.execute("UPDATE model_versions SET status='active', activated_at=? WHERE version=?", (now(), version))
            return True

    def active_version(self, face_id, algorithm="rf_lstm") -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM model_versions WHERE face_id=? AND algorithm=? AND status='active'",
                          (face_id, algorithm)).fetchone()
            return self._ver_row(r) if r else None

    def latest_version(self, face_id, algorithm="rf_lstm") -> dict | None:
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
    def save_prediction(self, face_id, target_cut, base_cut, version, values, algorithm="rf_lstm"):
        with self.conn() as c:
            c.execute("INSERT OR REPLACE INTO predictions (face_id, target_cut, algorithm, base_cut,"
                      " model_version, vals, created_at) VALUES (?,?,?,?,?,?,?)",
                      (face_id, int(target_cut), algorithm, int(base_cut), version,
                       _dumps(to_json_values(values)), now()))

    @staticmethod
    def _pred_row(r) -> dict:
        d = dict(r)
        d["values"] = _loads(d.pop("vals"))
        return d

    def get_prediction(self, face_id, target_cut, algorithm="rf_lstm") -> dict | None:
        with self.conn() as c:
            r = c.execute("SELECT * FROM predictions WHERE face_id=? AND target_cut=? AND algorithm=?",
                          (face_id, int(target_cut), algorithm)).fetchone()
        return self._pred_row(r) if r else None

    def get_predictions(self, face_id, target_cut) -> dict[str, dict]:
        """同一目标刀下每个算法的预测，供接入评分逐个算法算 MAE。"""
        with self.conn() as c:
            rows = c.execute("SELECT * FROM predictions WHERE face_id=? AND target_cut=?",
                             (face_id, int(target_cut))).fetchall()
        return {r["algorithm"] or "rf_lstm": self._pred_row(r) for r in rows}

    def score_prediction(self, face_id, target_cut, mae, baseline_mae, algorithm="rf_lstm"):
        with self.conn() as c:
            c.execute("UPDATE predictions SET mae=?, baseline_mae=? WHERE face_id=? AND target_cut=? AND algorithm=?",
                      (mae, baseline_mae, face_id, int(target_cut), algorithm))

    def live_mae(self, face_id, n=30, algorithm="rf_lstm") -> dict:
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

    # ---------- train_requests ----------
    def add_train_request(self, mode, requested_by, algorithm="rf_lstm") -> int:
        with self.conn() as c:
            return c.execute("INSERT INTO train_requests (mode, status, requested_by, algorithm, requested_at)"
                             " VALUES (?, 'queued', ?, ?, ?)",
                             (mode, requested_by, algorithm, now())).lastrowid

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
