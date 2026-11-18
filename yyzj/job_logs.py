"""训练任务产物（var/logs/jobs 下的日志与结果目录）的清理。

每个任务会留下 ``<id>.log``、``<id>-<算法>.log`` 和结果目录 ``<id>/``。这些文件和 jobs 表记录
一样只增不减：6 个月后目录里会有几千个文件。这里提供两件事：删除面/任务时清掉全部产物，
以及 trainer 守护进程定期清理“已结束且足够旧”的任务。
"""
from __future__ import annotations

import logging
import re
import shutil
import time
from pathlib import Path

log = logging.getLogger("yyzj.job_logs")

# <id>.log / <id>-<算法>.log / <id>-<算法>.json / <id>/
_ARTIFACT = re.compile(r"^(\d+)(?:-[^.\/]+)?(?:\.(?:log|json))?$")


def remove_job_artifacts(log_dir, job_id: int) -> int:
    """删除某个任务的全部产物，返回删除的条目数；失败只记日志。"""
    log_dir = Path(log_dir)
    removed = 0
    if not log_dir.is_dir():
        return 0
    for entry in log_dir.iterdir():
        m = _ARTIFACT.match(entry.name)
        if not m or int(m.group(1)) != int(job_id):
            continue
        try:
            shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            removed += 1
        except OSError as exc:
            log.warning("删除任务产物失败 %s：%s", entry, exc)
    return removed


def prune_job_artifacts(store, log_dir, *, keep_days: float = 30.0, keep_latest: int = 50) -> dict:
    """清理旧任务：已结束、结束时间早于 keep_days 天且不在最近 keep_latest 个之内的任务，
    连同记录和产物一起删除；再清理库里已经没有记录的孤儿产物。返回统计。"""
    log_dir = Path(log_dir)
    stats = {"jobs": 0, "orphans": 0}
    if keep_days <= 0:
        return stats                              # 0 表示不清理
    cutoff = time.time() - keep_days * 86400
    deleted = store.prune_jobs(before_ts=cutoff, keep_latest=keep_latest)
    for job in deleted:
        remove_job_artifacts(log_dir, job["id"])
    stats["jobs"] = len(deleted)
    if log_dir.is_dir():
        known = store.job_ids()
        for entry in list(log_dir.iterdir()):
            m = _ARTIFACT.match(entry.name)
            if not m or int(m.group(1)) in known:
                continue
            try:
                if entry.stat().st_mtime > cutoff:
                    continue                      # 太新的先留着，可能是刚创建的任务
                shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
                stats["orphans"] += 1
            except OSError as exc:
                log.warning("清理孤儿任务产物失败 %s：%s", entry, exc)
    if stats["jobs"] or stats["orphans"]:
        log.info("清理旧训练任务：记录 %d 个，孤儿产物 %d 个（保留 %g 天 / 最近 %d 个）",
                 stats["jobs"], stats["orphans"], keep_days, keep_latest)
    return stats
