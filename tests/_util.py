"""测试共用：生成临时工作面 profile，避免读取仓库里的现场配置。"""
from __future__ import annotations

import json
from pathlib import Path

from yyzj.config import load_config

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HISTORY = ROOT / "datas" / "40109总推进距离矿压数据.xlsx"
DEFAULT_MODEL = ROOT / "models" / "activity" / "alz" / "pressure_activity_model.joblib"


def write_profile(base: Path, *, fid: str = "40109", n_supports: int = 172,
                  history_xlsx: str | None = None, algorithms: list[str] | None = None) -> Path:
    profiles = base / "profiles"
    profiles.mkdir(parents=True, exist_ok=True)
    history = history_xlsx or DEFAULT_HISTORY.as_posix()
    alg_line = f"algorithms = {json.dumps(algorithms)}\n" if algorithms else ""
    (profiles / f"{fid}.toml").write_text(f'''
id = "{fid}"
name = "test-{fid}"
n_supports = {n_supports}
step_m = 0.865
history_xlsx = "{history}"
{alg_line}
[source]
type = "opcua"
url = "opc.tcp://127.0.0.1:1"
index_start = 1
index_end = {n_supports}
points = ["左前立柱压力", "右前立柱压力"]
tag = "mock"
[recognizer]
model = "{DEFAULT_MODEL.as_posix()}"
state = "{(base / 'recognizer_state.json').as_posix()}"
''', encoding="utf-8")
    return profiles


def load_test_config(base: Path, *, fid: str = "40109", n_supports: int = 172,
                     history_xlsx: str | None = None, algorithms: list[str] | None = None,
                     overrides: dict | None = None):
    profiles = write_profile(base, fid=fid, n_supports=n_supports,
                             history_xlsx=history_xlsx, algorithms=algorithms)
    workspaces = base / "var" / "faces"
    merged = {"paths": {"workspaces_dir": str(workspaces),
                        "var_dir": str(workspaces / fid)}}
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return load_config(faces_dir=profiles, overrides=merged)
