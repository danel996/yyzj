"""5 分钟双通道数据接入（pb_hgb 用）。

两条路径：
    import_excel_dir(folder, db, cfg)   一次性导入监测系统导出的 Excel（A/B 各若干文件）
    P5PollingSource                     现场库增量轮询（[source5].enabled=false 时不启动）

存储见 yyzj/storage/db.py 的 p5 表：一行一个 (时刻, 通道)，vals 为该时刻 172 架压力。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import numpy as np
import sqlalchemy as sa

from yyzj.config import Config
from yyzj.storage.db import Db, to_json_values

CH_A, CH_B = "A", "B"
STEP_MIN = 5.0


def _split_files(folder) -> tuple[list[Path], list[Path]]:
    """按文件名前缀分 A（压力数据）/ B（左后压力数据）；左后文件不会被误判为 A。"""
    p = Path(folder)
    return sorted(p.glob("压力数据*.xlsx")), sorted(p.glob("左后压力数据*.xlsx"))


def import_excel_dir(folder, db: Db, cfg: Config, log=print) -> dict:
    """导入目录下的 5 分钟 Excel。幂等：重复导入只覆盖同一 (时刻, 通道)。"""
    from pb_hgb.zhijia_forecast import load_excel

    files_a, files_b = _split_files(folder)
    if not files_a or not files_b:
        raise FileNotFoundError(f"{folder} 下没有找到「压力数据*.xlsx」与「左后压力数据*.xlsx」")
    grid, A, B = load_excel([str(f) for f in files_a], [str(f) for f in files_b], step_min=STEP_MIN)
    n = int(cfg.face.n_supports)
    if A.shape[1] < n or B.shape[1] < n:
        raise ValueError(f"Excel 支架列数（A={A.shape[1]}、B={B.shape[1]}）少于 [face].n_supports={n}")
    before = db.p5_stats(cfg.face.id)["rows"]
    rows = []
    for i, ts in enumerate(grid):
        stamp = ts.strftime("%Y-%m-%d %H:%M:%S")
        rows.append({"ts": stamp, "channel": CH_A, "values": to_json_values(A[i, :n])})
        rows.append({"ts": stamp, "channel": CH_B, "values": to_json_values(B[i, :n])})
    written = db.upsert_p5(cfg.face.id, rows, source="real")
    after = db.p5_stats(cfg.face.id)
    stats = {
        "files": {"A": len(files_a), "B": len(files_b)},
        "times": int(len(grid)),
        "written": written,
        "new_rows": max(0, after["rows"] - before),
        "overwritten": written - max(0, after["rows"] - before),
        "first_ts": str(grid[0]),
        "last_ts": str(grid[-1]),
        "missing_A": int(np.isnan(A[:, :n]).sum()),
        "missing_B": int(np.isnan(B[:, :n]).sum()),
    }
    log(f"导入 5 分钟数据：{stats['times']} 个时刻 × 2 通道（新增 {stats['new_rows']} 行、"
        f"覆盖 {stats['overwritten']} 行），{stats['first_ts']} ~ {stats['last_ts']}，"
        f"缺测 A {stats['missing_A']} / B {stats['missing_B']} 个")
    return stats


def p5_summary(db: Db, cfg: Config) -> dict:
    """供 run.py check / bootstrap 打印：p5 行数、时间跨度、A/B 覆盖度。"""
    st = db.p5_stats(cfg.face.id)
    ch = st.get("channels", {})
    return {
        "rows": st["rows"],
        "first_ts": st["first_ts"],
        "last_ts": st["last_ts"],
        "A": ch.get(CH_A, {}).get("rows", 0),
        "B": ch.get(CH_B, {}).get("rows", 0),
        "covered": bool(ch.get(CH_A)) and bool(ch.get(CH_B)),
    }


def _fmt_time(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)[:19]


class P5PollingSource:
    """按时刻水位线增量读取现场 A/B 两张 5 分钟表。

    结构照抄 yyzj/ingest/sources.py 的 SqlPollingSource：现场开通时只需改 [source5] 的
    url / 表名 / 列名并置 enabled=true。
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.tag = cfg.source5.tag
        self.engine = sa.create_engine(cfg.sqlite_url(cfg.source5.url), pool_pre_ping=True)
        self._tables: dict[str, sa.Table | None] = {}

    def _tbl(self, name: str) -> sa.Table | None:
        if name not in self._tables:
            if not sa.inspect(self.engine).has_table(name):
                self._tables[name] = None
            else:
                self._tables[name] = sa.Table(name, sa.MetaData(), autoload_with=self.engine)
        return self._tables[name]

    def fetch(self, after_ts: str | None = None, limit: int | None = None) -> list[dict]:
        s, n = self.cfg.source5, int(self.cfg.face.n_supports)
        out: list[dict] = []
        for channel, name in ((CH_A, s.table_a), (CH_B, s.table_b)):
            t = self._tbl(name)
            if t is None:
                continue
            sup = [t.c[s.support_col.format(i=i)] for i in range(1, n + 1)]
            q = sa.select(t.c[s.time_col], *sup).order_by(t.c[s.time_col]).limit(limit or s.batch_limit)
            if after_ts:
                q = q.where(t.c[s.time_col] > after_ts)
            with self.engine.connect() as conn:
                rows = conn.execute(q).fetchall()
            out += [{"ts": _fmt_time(r[0]), "channel": channel,
                     "values": [None if x is None else float(x) for x in r[1:]]} for r in rows]
        out.sort(key=lambda r: (r["ts"] or "", r["channel"]))
        return out

    def close(self):
        self.engine.dispose()
