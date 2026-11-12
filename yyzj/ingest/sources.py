"""数据源：SQL（旧兼容）、标准逐刀 xlsx、OPC UA（由内置采集任务负责）。"""
from __future__ import annotations

import re
from datetime import datetime

import pandas as pd
import sqlalchemy as sa

from yyzj.config import Config


def remote_table(meta: sa.MetaData, cfg: Config) -> sa.Table:
    """对方宽表结构（旧 SQL 兼容库/测试按此建表；现场库通过反射读取）。"""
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


class XlsxPollingSource:
    """轮询标准逐刀表 xlsx，按刀号水位线返回新行。

    列：相对刀数 | 推进距离/m | 进刀时间 | 1# .. N#。
    允许首行标题 + 第二行列名，或只有一行列名；按列名识别，不依赖固定行号。
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.tag = cfg.source.tag or "xlsx"
        self.path = cfg.path(cfg.source.path)
        self.sheet = cfg.source.sheet or 0
        self.n = int(cfg.face.n_supports)

    def _read_rows(self) -> list[dict]:
        if not self.path.is_file():
            return []
        raw = pd.read_excel(self.path, sheet_name=self.sheet, header=None, engine="openpyxl")
        if raw.empty:
            return []

        header_idx = None
        for i in range(min(10, len(raw))):
            vals = {str(x).strip() for x in raw.iloc[i].tolist() if pd.notna(x)}
            if "相对刀数" in vals:
                header_idx = i
                break
        if header_idx is None:
            raise ValueError(f"标准逐刀表缺少‘相对刀数’列名：{self.path}")

        headers = [str(x).strip() if pd.notna(x) else "" for x in raw.iloc[header_idx].tolist()]

        def col(*names: str) -> int | None:
            for name in names:
                if name in headers:
                    return headers.index(name)
            return None

        cut_i = col("相对刀数")
        dist_i = col("推进距离/m", "推进距离")
        time_i = col("进刀时间")
        if cut_i is None or time_i is None:
            raise ValueError(f"标准逐刀表缺少必要列（相对刀数/进刀时间）：{self.path}")

        support_cols: list[tuple[int, int]] = []
        for j, name in enumerate(headers):
            m = re.fullmatch(r"(\d+)#", name)
            if m:
                support_cols.append((int(m.group(1)), j))
        support_cols.sort()
        if len(support_cols) != self.n:
            # 兼容没有 # 后缀的表：取前三列之后的 N 列
            if len(headers) >= 3 + self.n:
                support_cols = [(i + 1, 3 + i) for i in range(self.n)]
            else:
                raise ValueError(f"标准逐刀表支架列数 {len(support_cols)} 与 n_supports={self.n} 不一致：{self.path}")

        df = raw.iloc[header_idx + 1:]
        rows: list[dict] = []
        for _, row in df.iterrows():
            try:
                cut_no = int(float(row.iloc[cut_i]))
            except (TypeError, ValueError):
                continue
            dist = row.iloc[dist_i] if dist_i is not None else None
            dist = None if pd.isna(dist) else float(dist)
            t = pd.to_datetime(row.iloc[time_i], errors="coerce")
            values = []
            for _, j in support_cols:
                v = pd.to_numeric(row.iloc[j], errors="coerce")
                values.append(None if pd.isna(v) else float(v))
            rows.append({"cut_no": cut_no, "distance_m": dist,
                         "cut_time": None if pd.isna(t) else t.strftime("%Y-%m-%d %H:%M:%S"),
                         "values": values})
        return rows

    def fetch(self, after_cut: int, limit: int | None = None) -> list[dict]:
        rows = [r for r in self._read_rows() if r["cut_no"] > int(after_cut)]
        # 同一刀号重复时保留最后一行；按刀号升序
        by_no = {r["cut_no"]: r for r in rows}
        out = [by_no[k] for k in sorted(by_no)]
        return out[:limit] if limit else out

    def close(self):
        pass
