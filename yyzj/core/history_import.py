"""历史逐刀表 → cuts 表。

历史数据以本地 SQLite 为唯一真相源：上传时就在这里一次性写入，
训练只读库、不再回头读 xlsx；xlsx 只剩“导入格式”和“导出格式”两个身份。

两条入口共用本模块：
- 上传接口（服务进程内，请求里直接导入，见 server/profiles.py）；
- CLI 重导入（运维后门，见 trainer/core.py）。API/UI 不提供覆盖入口。
"""
from __future__ import annotations

import numpy as np

from yyzj.config import Config
from yyzj.core.data import CutTable, HistoryInfo
from yyzj.core.quality import check_cut
from yyzj.storage.db import Db

# 历史刀统一打这个来源标记，和实时采集（opcua/mock）、仿真（sim）区分开。
# 这样 delete_cuts_by_source() 可以精确清掉“历史那批”而不动实时刀。
HISTORY_SOURCE = "history"


def _check_cancel(cancel=None):
    if cancel is not None and cancel():
        from yyzj.core.cancel import Cancelled
        raise Cancelled("任务已请求取消")


def _validate_geometry(cfg: Config, info: HistoryInfo) -> None:
    """历史表几何必须与工作面配置一致，否则后续所有编号/距离都不可信。"""
    if (info.support_spacing_m is not None and cfg.face.support_spacing_m is not None
            and abs(float(info.support_spacing_m) - float(cfg.face.support_spacing_m))
            > max(0.02, float(cfg.face.support_spacing_m) * 0.02)):
        raise ValueError(f"历史支架间距 {info.support_spacing_m:g} 与工作面 "
                         f"{float(cfg.face.support_spacing_m):g} 不一致")
    if (info.step_m is not None
            and abs(float(info.step_m) - float(cfg.face.step_m))
            > max(0.05, float(cfg.face.step_m) * 0.05)):
        raise ValueError(f"历史推进步距 {info.step_m:g} 与工作面 {float(cfg.face.step_m):g} 不一致")


def import_history(cfg: Config, db: Db, table: CutTable, info: HistoryInfo, *,
                   store=None, log=print, reimport: bool = False,
                   cancel=None, source: str = HISTORY_SOURCE) -> dict:
    """把已解析的历史宽表写入 cuts，并推进编号水位。返回 history_meta。

    - 历史是既成事实：一律 auto_approved，qc 明细照存供界面标红；
      历史刀不进审核队列（否则一次上传会灌进上百条待审）。
    - reimport=True 时按刀号覆盖；已人工审核过的刀仍跳过，避免毁掉审核结论。
    """
    errors = [i for i in info.issues if i.get("level") == "error"]
    if errors:
        raise ValueError("历史数据体检未通过：" + "；".join(i["message"] for i in errors))
    _validate_geometry(cfg, info)

    face = cfg.face.id
    inserted, approved, skipped = 0, 0, 0
    prev: list[dict] = []
    for i in range(len(table)):
        if i % 50 == 0:
            _check_cancel(cancel)
        values = [None if not np.isfinite(x) else float(x) for x in table.values[i]]
        distance = float(table.distance_m[i]) if np.isfinite(table.distance_m[i]) else None
        cut = {"cut_no": int(table.cut_no[i]), "distance_m": distance,
               "cut_time": table.cut_time[i], "values": values}
        qc = check_cut(values, prev[-5:], cut, cfg)
        status = "auto_approved"
        if reimport:
            existing = db.get_cut(face, cut["cut_no"])
            if existing is not None and existing.get("reviewer"):
                log(f"跳过已人工审核的第 {cut['cut_no']} 刀（重导入不覆盖）")
                skipped += 1
                prev.append(cut)
                continue
            db.upsert_cut(face, cut["cut_no"], distance, cut["cut_time"], values,
                          source, status, qc, qc.get("excluded"))
        else:
            inserted += db.insert_cut(face, cut["cut_no"], distance, cut["cut_time"], values,
                                      source, status, qc, qc.get("excluded"))
        approved += 1
        prev.append(cut)

    # 历史是可信来源：导入后把编号确认水位推到历史末刀；
    # 现场新刀（> 该水位）在操作员点“确认编号无误”之前不进训练。
    max_cut = db.max_cut(face)
    last = db.recent_cuts(face, 1)
    last_dist = float(last[0]["distance_m"] or 0.0) if last else 0.0
    cur = db.get_numbering(face)
    until = max(int(cur.get("confirmed_until_cut") or 0),
                int(table.cut_no[-1]) if len(table) else 0)
    fields = {"confirmed_until_cut": until}
    next_cut = cur.get("next_cut_no")
    if not next_cut or int(next_cut) <= max_cut:
        fields.update(next_cut_no=max_cut + 1,
                      next_distance_m=round(last_dist + float(cfg.face.step_m), 4))
    db.set_numbering(face, **fields)

    meta = info.as_dict()
    meta["approved_cut_count"] = approved
    meta["source"] = source
    if store is not None:
        store.set_history_meta(face, meta)
    log(f"导入历史 {len(table)} 刀（新增 {inserted}，通过 {approved}"
        + (f"，跳过已审 {skipped}" if skipped else "") + "）")
    return meta
