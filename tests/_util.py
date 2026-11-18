"""测试共用：在临时配置库里创建一个工作面。"""
from __future__ import annotations

import importlib
from pathlib import Path

from yyzj.config import load_config
from yyzj.config_store import ConfigStore
from yyzj.ingest.recognizer.registry import builtin_model_path

# 40180 识别器的判刀服务类（识别器已迁到顶层 recognizers/ 插件目录，目录名不是合法标识符，只能动态导入）
CutService = importlib.import_module("recognizers.40180-20261108.detector").PressureActivityService

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_HISTORY = ROOT / "datas" / "40109总推进距离矿压数据.xlsx"
DEFAULT_MODEL = builtin_model_path()


def face_payload(base: Path, *, fid: str = "40109", n_supports: int = 172,
                 history_xlsx: str | None = None, algorithms: list[str] | None = None,
                 recognizer_id: str | None = None) -> dict:
    workspaces = base / "var" / "faces"
    history = history_xlsx or DEFAULT_HISTORY.as_posix()
    return {
        "id": fid,
        "name": f"test-{fid}",
        "n_supports": n_supports,
        "step_m": 0.865,
        "support_spacing_m": 1.75,
        "face_length_m": round(n_supports * 1.75, 3),
        "history_xlsx": history,
        "algorithms": algorithms or [],
        "source": {
            "type": "opcua",
            "url": "opc.tcp://127.0.0.1:1",
            "namespace_index": 2,
            "timeout_seconds": 15.0,
            "node_id_mode": "string",
            "node_id_template": "ns={namespace};s=shields/{index}/sensor/{point_id}",
            "index_start": 1,
            "index_end": n_supports,
            "index_step": 1,
            "points": ["左前立柱压力", "右前立柱压力"],
            "point_ids": {"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"},
            "refresh_seconds": 1.0,
            "time_step_seconds": 0.0,
            "tag": "mock",
        },
        "recognizer": {
            **({"id": recognizer_id} if recognizer_id else {}),
            "state": (workspaces / fid / "recognizer_state.json").as_posix(),
            "decision_minutes": 5,
            "start_cut": 1,
            "base_distance_m": 0.0,
            "maintenance_start_hour": 8,
            "maintenance_end_hour": 16,
            "pressure_min": 0.0,
            "pressure_max": 85.0,
            "fill_value": 30.0,
            "threshold": None,
            "min_gap_bins": None,
            "valid_ratio_min": None,
        },
    }


def load_test_config(base: Path, *, fid: str = "40109", n_supports: int = 172,
                     history_xlsx: str | None = None, algorithms: list[str] | None = None,
                     overrides: dict | None = None, recognizer_id: str | None = None):
    workspaces = base / "var" / "faces"
    merged = {"paths": {"workspaces_dir": str(workspaces),
                        "var_dir": str(workspaces / fid)}}
    for key, value in (overrides or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    store = ConfigStore(base / "config" / "yyzj.db")
    payload = face_payload(base, fid=fid, n_supports=n_supports,
                           history_xlsx=history_xlsx, algorithms=algorithms,
                           recognizer_id=recognizer_id)
    if store.get_face(fid) is None:
        store.create_face(payload)
    cfg = load_config(store=store, overrides=merged)
    return cfg
