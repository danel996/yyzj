"""数据源抽象。当前对接仿真库；现场对接时改 config.toml [source] 的 url 和字段映射即可。"""
from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa

from yyzj.config import Config


def remote_table(meta: sa.MetaData, cfg: Config) -> sa.Table:
    """对方宽表结构（仿真库按此建表；现场库通过反射读取）。"""
    s = cfg.source
    cols = [sa.Column(s.cut_col, sa.Integer, primary_key=True),
            sa.Column(s.distance_col, sa.Float),
            sa.Column(s.time_col, sa.String(19))]
    cols += [sa.Column(s.support_col.format(i=i), sa.Float) for i in range(1, cfg.face.n_supports + 1)]
    return sa.Table(s.table, meta, *cols)


def _fmt_time(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    return str(v)[:19]


class SqlPollingSource:
    """按刀号水位线增量读取：SELECT ... WHERE cut_col > :after ORDER BY cut_col LIMIT n。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.tag = cfg.source.tag
        self.engine = sa.create_engine(cfg.sqlite_url(cfg.source.url), pool_pre_ping=True)
        self._table = None

    def _tbl(self) -> sa.Table | None:
        if self._table is None:
            if not sa.inspect(self.engine).has_table(self.cfg.source.table):
                return None
            self._table = sa.Table(self.cfg.source.table, sa.MetaData(), autoload_with=self.engine)
        return self._table

    def fetch(self, after_cut: int, limit: int | None = None) -> list[dict]:
        t = self._tbl()
        if t is None:
            return []
        s, n = self.cfg.source, self.cfg.face.n_supports
        sup = [t.c[s.support_col.format(i=i)] for i in range(1, n + 1)]
        q = (sa.select(t.c[s.cut_col], t.c[s.distance_col], t.c[s.time_col], *sup)
             .where(t.c[s.cut_col] > after_cut).order_by(t.c[s.cut_col]).limit(limit or s.batch_limit))
        with self.engine.connect() as conn:
            rows = conn.execute(q).fetchall()
        return [{"cut_no": int(r[0]),
                 "distance_m": None if r[1] is None else float(r[1]),
                 "cut_time": _fmt_time(r[2]),
                 "values": [None if x is None else float(x) for x in r[3:]]} for r in rows]

    def close(self):
        self.engine.dispose()
