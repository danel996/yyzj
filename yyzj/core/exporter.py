"""把本地库的刀记录导出为标准逐刀宽表（xlsx）。

列与导入器 `yyzj.core.data.load_history_file` 完全一致，所以导出的文件可以
直接通过界面的「历史数据」上传回任意工作面，然后重新训练。

只做这一件事：全量导出当前库里的所有刀。
"""
from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path

import pandas as pd


def build_frame(cfg, cuts: list[dict]) -> pd.DataFrame:
    """刀记录 → 标准宽表：相对刀数 | 推进距离/m | 进刀时间 | 1#..N#。"""
    n = int(cfg.face.n_supports)
    rows = []
    for cut in cuts:
        values = list(cut.get("values") or [])
        if len(values) < n:
            values += [None] * (n - len(values))
        row = {
            "相对刀数": int(cut["cut_no"]),
            "推进距离/m": cut.get("distance_m"),
            "进刀时间": pd.to_datetime(cut.get("cut_time"), errors="coerce"),
        }
        for i, value in enumerate(values[:n], start=1):
            row[f"{i}#"] = value
        rows.append(row)
    columns = (["相对刀数", "推进距离/m", "进刀时间"]
               + [f"{i}#" for i in range(1, n + 1)])
    return pd.DataFrame(rows, columns=columns)


def export_bytes(cfg, db) -> tuple[bytes, str]:
    """返回 (xlsx 字节, 建议文件名)；库里没有刀时抛 ValueError。"""
    cuts = db.all_cuts(cfg.face.id)
    if not cuts:
        raise ValueError("本地库没有可导出的刀")
    frame = build_frame(cfg, cuts)
    buffer = BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl", datetime_format="yyyy-mm-dd hh:mm:ss") as writer:
        frame.to_excel(writer, sheet_name="逐刀表", index=False)
    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    name = f"逐刀表_{cfg.face.id}_{cuts[0]['cut_no']}-{cuts[-1]['cut_no']}_{stamp}.xlsx"
    return buffer.getvalue(), name


def export_to_file(cfg, db, out: Path | None = None) -> Path:
    """写盘版本（命令行用）；out 省略时写到 <工作面目录>/exports/。"""
    payload, name = export_bytes(cfg, db)
    target = Path(out) if out else Path(cfg.var_dir) / "exports" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return target
