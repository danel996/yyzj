"""训练触发的回归测试：created_at 两种时间格式。"""
from datetime import datetime, timedelta

from tests._util import load_test_config
from yyzj.storage.db import Db
from yyzj.trainer import core


# ---------- 训练触发 / 时间格式 ----------
def test_due_mode_accepts_isoformat_and_space(tmp_path):
    cfg = load_test_config(tmp_path)
    db = Db(cfg.db_path)
    face = cfg.face.id
    n = cfg.face.n_supports
    for cut in (1, 2, 3):
        db.insert_cut(face, cut, float(cut), f"2026-01-0{cut} 00:00:00", [30.0] * n, "sim",
                      "auto_approved", {"ok": True, "issues": []})
    db.add_version("v9001", face, "active", "full", 1, 2, False, {}, None)
    # 用相对当前的时间，避免写死日期后超过 full_retrain_hours 导致测试随时间失效；
    # 两种格式（ISO 的 T 与空格）都要被 fromisoformat 接受。
    old_full = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%S")
    recent = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?",
                  (old_full, "v9001"))
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="RF_LSTM") == "full"
    with db.conn() as c:
        c.execute("UPDATE model_versions SET created_at=? WHERE version=?",
                  (recent, "v9001"))
    assert core.due_mode(cfg, db, {"train_every_n_cuts": 1}, algorithm="RF_LSTM") == "finetune"
