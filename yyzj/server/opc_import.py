"""OPC 分钟证据 xlsx 补录：模板生成与表格解析。

表格第一列为 minute，其后依次是左前 1..n、右前 1..n 支架压力；空单元格存为 null。
只产出 opc_minutes 行，不写 cuts、不计刀。
"""
from __future__ import annotations

import io
import math
import numbers

import pandas as pd

from yyzj.server.heatmap import FMT, parse_time

SHEET_NAME = "minutes"
MAX_ROWS = 10000


def _columns(n_supports: int) -> list[str]:
    return (["minute"]
            + [f"L{i}" for i in range(1, n_supports + 1)]
            + [f"R{i}" for i in range(1, n_supports + 1)])


def build_template_xlsx(face_id: str, n_supports: int) -> bytes:
    """生成带表头和一行空白样例的 xlsx 模板。"""
    n = max(1, int(n_supports))
    row: list[object] = ["2026-12-10 03:25:00"] + [None] * (2 * n)
    df = pd.DataFrame([row], columns=_columns(n))
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name=SHEET_NAME)
        writer.close()
    return buf.getvalue()


def _minute(value: object) -> str:
    if isinstance(value, pd.Timestamp):
        return value.replace(second=0, microsecond=0).strftime(FMT)
    text = "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value)
    moment = parse_time(text)
    if moment is None:
        raise ValueError(f"分钟格式无法识别：{value!r}")
    return moment.replace(second=0, microsecond=0).strftime(FMT)


def _pressure(value: object, where: str) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, pd.Timestamp):
        raise ValueError(f"{where} 不是压力值")
    if isinstance(value, bool) or not isinstance(value, numbers.Real):
        raise ValueError(f"{where} 只能是数字或空单元格")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(f"{where} 含非法数值")
    return v


def parse_backfill_xlsx(raw: bytes, n_supports: int) -> list[dict]:
    """解析 xlsx 为 heatmap.normalize_backfill 可接受的行。"""
    n = int(n_supports)
    try:
        df = pd.read_excel(io.BytesIO(raw), sheet_name=0, header=0)
    except Exception as exc:
        raise ValueError(f"xlsx 解析失败：{exc}") from exc
    expected = 1 + 2 * n
    if len(df.columns) != expected:
        raise ValueError(f"需要 {expected} 列（minute + 左前 {n} + 右前 {n}），实际 {len(df.columns)} 列")
    if len(df) > MAX_ROWS:
        raise ValueError(f"一次最多补录 {MAX_ROWS} 行")

    rows: list[dict] = []
    for idx, record in enumerate(df.itertuples(index=False, name=None), start=2):
        minute = _minute(record[0])
        values = [_pressure(v, f"第 {idx} 行第 {j + 1} 列") for j, v in enumerate(record[1:], start=1)]
        rows.append({"minute": minute, "left": values[:n], "right": values[n:]})
    if not rows:
        raise ValueError("表格没有数据行")
    return rows
