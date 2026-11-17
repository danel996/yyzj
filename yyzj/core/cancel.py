"""协作式取消信号：训练任务在检查点抛出，服务端将其标记为 cancelled。"""
from __future__ import annotations


class Cancelled(RuntimeError):
    """用户请求取消当前训练任务。"""
