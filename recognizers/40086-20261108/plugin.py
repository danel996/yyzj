"""40086-20261108 识别器插件入口：逐刀快照，无模型、不可训练。"""
from .detector import SnapshotService

SPEC = {
    "title": "逐刀快照（40086，2026-11-08）",
    "description": "40086 是 40108 数据的 mock 演示面，用历史第 1001–1025 刀经 mock OPC 回放。"
                   "每次整帧压力稳定地变化一次就记一刀；无模型，不需要训练。",
}


def create_service(cfg, *, model_path=None, state_file, maintenance_enabled=True):
    r = cfg.recognizer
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
    )
