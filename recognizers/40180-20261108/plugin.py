"""40180-20261108 识别器插件入口：压力特征 + 机器学习模型判刀。"""
from pathlib import Path

from .detector import PressureActivityService

REC_ID = Path(__file__).resolve().parent.name

SPEC = {
    "title": "压力特征识别（40180，2026-11-08）",
    "description": "由 1 分钟压力序列提取特征，用 ExtraTrees 模型判断新进刀；"
                   "带内置 40180 模型，支持按面训练专用模型。",
}


def create_service(cfg, *, model_path, state_file, maintenance_enabled=True):
    """按面配置构造识别服务（继承平台层 CutTracker，只覆盖判刀）。"""
    r = cfg.recognizer
    return PressureActivityService(
        model_file=model_path, state_file=state_file, recognizer_id=REC_ID,
        supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
        start_cut=int(r.start_cut), base_distance=float(r.base_distance_m),
        decision_minutes=int(r.decision_minutes),
        maintenance_start_hour=int(r.maintenance_start_hour),
        maintenance_end_hour=int(r.maintenance_end_hour),
        maintenance_enabled=maintenance_enabled,
        pressure_min=float(r.pressure_min), pressure_max=float(r.pressure_max),
        fill_value=float(r.fill_value), threshold=r.threshold,
        min_gap_bins=r.min_gap_bins, valid_ratio_min=r.valid_ratio_min,
    )
