"""识别器注册表元数据。

识别器 = 顶层 `recognizers/<id>/` 下的一个代码包（目录名即识别器 ID）。
新增/替换识别器只需拷贝目录，不改平台代码：

1. 目录里放 `plugin.py`，声明 `SPEC`（见下）并实现 `create_service`；
2. 有内置模型就放 `model.joblib` + `meta.json`；
3. 可训练的识别器另放 `train.py`（接口见 `docs/识别器接入指南.md`）。

扫描与加载见 `yyzj/ingest/recognizer/plugins.py`。
"""
from __future__ import annotations

import importlib
import re
from dataclasses import dataclass

# 目录名即 ID：字母/数字/下划线/短横线；允许数字开头（如 40108-20261108）。
RECOGNIZER_ID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z_-]{0,63}$")

# 平台层对所有识别器统一约定的文件名
MODEL_FILE = "model.joblib"
META_FILE = "meta.json"


@dataclass(frozen=True)
class RecognizerSpec:
    """一个识别器的静态元数据；由 plugin.SPEC 填充，id 取自目录名。"""

    id: str
    package: str
    title: str
    description: str = ""
    # 是否带内置模型（目录里有 model.joblib）
    has_model: bool = False
    # 是否支持按面训练（目录里有 train.py）；不可训练时界面/API 一律禁用训练
    trainable: bool = False

    def load_plugin(self):
        """导入识别器包内的 plugin 模块（延迟导入）。"""
        return importlib.import_module(f"{self.package}.plugin")

    def load_module(self, name: str):
        return importlib.import_module(f"{self.package}.{name}")

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "description": self.description,
                "has_model": self.has_model, "trainable": self.trainable}
