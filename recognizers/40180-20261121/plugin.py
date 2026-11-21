"""40180-20261121 识别器插件入口：逐刀快照，无模型、不可训练。"""
from .detector import SnapshotService

SPEC = {
    "title": "逐刀快照（40180，2026-11-21）",
    "description": "40180 验收面：mock 回放 40108 第 801–1025 刀；每次整帧压力稳定变化记一刀，"
                   "整帧压力都低于停机阈值时忽略；无模型，不需要训练。",
}


def create_service(cfg, *, model_path=None, state_file, maintenance_enabled=True):
    r = cfg.recognizer
    clean = getattr(cfg, "clean", None)
    low_mpa = float(getattr(clean, "min_valid_mpa", 5.0)) if clean is not None else 5.0
    return SnapshotService(
        state_file,
        supports=int(cfg.face.n_supports), advance=float(cfg.face.step_m),
        start_cut=int(r.start_cut), base_distance=float(r.base_distance_m),
        decision_minutes=int(r.decision_minutes),
        maintenance_start_hour=int(r.maintenance_start_hour),
        maintenance_end_hour=int(r.maintenance_end_hour),
        maintenance_enabled=maintenance_enabled,
        pressure_min=float(r.pressure_min), pressure_max=float(r.pressure_max),
        fill_value=float(r.fill_value),
        low_mpa=low_mpa,
    )
