"""统一日志配置：控制台 + ``var/logs/<进程名>.log`` 轮转文件。

现场排查“偶尔卡顿一段时间、随后集中推送”一类问题时，控制台内容很容易被刷掉，
必须同时落盘。服务进程与训练器分别写 ``serve.log`` / ``trainer.log``，便于按时间对照：
训练器的重训练与服务的推理卡顿往往发生在同一时间点。
"""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 毫秒时间戳是排查“卡了多久”的关键，不要省
_FORMAT = "%(asctime)s.%(msecs)03d %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_MAX_BYTES = 8 * 1024 * 1024
_BACKUP_COUNT = 5
_HANDLER_MARK = "_yyzj_log_handler"
NO_CONSOLE_ENV = "YYZJ_NO_CONSOLE_LOG"

# TensorFlow / matplotlib 等首次导入会打大量 INFO，现场不需要
_NOISY_LOGGERS = ("tensorflow", "absl", "matplotlib", "PIL", "urllib3", "asyncio", "asyncua")


class _BomRotatingFileHandler(RotatingFileHandler):
    """新建日志文件时写 UTF-8 BOM，后续追加不重复写。

    Windows 记事本、VS Code 等会把无 BOM 的 UTF-8 文件按系统 ANSI（中文系统为
    GBK）解码，中文日志显示成乱码；文件头有 BOM 时能稳定识别为 UTF-8。
    轮转出的新文件同样带 BOM，进程重启后追加到已有文件则不再插入 BOM。
    """

    def _open(self):
        path = Path(self.baseFilename)
        fresh = not path.exists() or path.stat().st_size == 0
        return self._builtin_open(
            self.baseFilename, self.mode,
            encoding="utf-8-sig" if fresh else "utf-8",
            errors=self.errors,
        )


def setup_logging(var_dir, name: str = "serve", level: str | int | None = None,
                  *, file: bool = True) -> logging.Logger:
    """配置根日志：控制台 + ``var/logs/<name>.log``。

    重复调用不会重复添加 handler（uvicorn 启动、测试里的 TestClient 都可能触发）。
    ``level`` 为空时读取环境变量 ``YYZJ_LOG_LEVEL``，默认 INFO；排查时可用 DEBUG。
    ``file=False`` 只输出到控制台，供并行训练子进程使用——多个进程同时写同一个
    轮转文件会互相破坏轮转状态。
    """
    level = level or os.environ.get("YYZJ_LOG_LEVEL", "INFO")
    if isinstance(level, str):
        # 环境变量写错时退回 INFO，不让日志配置本身把服务启动搞崩
        level = getattr(logging, level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if any(getattr(h, _HANDLER_MARK, False) for h in root.handlers):
        return root

    formatter = logging.Formatter(_FORMAT, _DATE_FORMAT)
    logs_dir = Path(var_dir) / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    if file:
        file_handler = _BomRotatingFileHandler(logs_dir / f"{name}.log", maxBytes=_MAX_BYTES,
                                               backupCount=_BACKUP_COUNT, encoding="utf-8")
        file_handler.setFormatter(formatter)
        setattr(file_handler, _HANDLER_MARK, True)
        root.addHandler(file_handler)

    # 由 serve 拉起的 trainer 把控制台重定向到 trainer-child.log（不会轮转）；它已经有自己的
    # 轮转日志 trainer.log，再往控制台写一份只会让 trainer-child.log 无限增长。
    # 只在本进程有自己的日志文件时才关控制台：并行训练 worker（file=False）靠控制台输出。
    if not (file and os.environ.get(NO_CONSOLE_ENV)):
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        setattr(console, _HANDLER_MARK, True)
        root.addHandler(console)

    for noisy in _NOISY_LOGGERS:
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return root
