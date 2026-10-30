"""5 分钟双通道导入：5 分钟网格、-1→NaN、幂等、缺行补齐与矩阵还原。"""
import numpy as np
import pandas as pd
import pytest

from yyzj.config import ROOT, load_config
from yyzj.ingest.p5 import import_excel_dir, p5_summary
from yyzj.storage.db import Db


@pytest.fixture()
def tiny_cfg(tmp_path):
    return load_config(ROOT / "config.toml", overrides={
        "paths": {"var_dir": str(tmp_path / "var")},
        "face": {"n_supports": 4},
        "source5": {"history_dir": str(tmp_path / "excel")},
    })


def _write_excel(folder, prefix, n=4, periods=20, skip_row=None, negative=False):
    folder.mkdir(parents=True, exist_ok=True)
    times = pd.date_range("2026-01-01 00:00", periods=periods, freq="5min")
    rows = []
    for i in range(periods):
        if i == skip_row:
            continue
        values = [30.0 + i + j for j in range(n)]
        if negative:
            values[0] = -1.0
        rows.append([times[i].strftime("%Y-%m-%d %H:%M:%S"), *values])
    title = ["压力云图数据表"] + [""] * n
    header = ["时间"] + [f"{j + 1}#" for j in range(n)]
    pd.DataFrame([title, header, *rows]).to_excel(folder / f"{prefix}.xlsx", header=False, index=False)
    return times


def test_import_is_idempotent_and_restores_matrix(tiny_cfg, tmp_path):
    times = _write_excel(tmp_path / "excel", "压力数据A")
    _write_excel(tmp_path / "excel", "左后压力数据A")
    db = Db(tiny_cfg.db_path)
    face = tiny_cfg.face.id

    stats = import_excel_dir(tmp_path / "excel", db, tiny_cfg, log=lambda *_: None)
    assert stats["times"] == len(times) == 20
    assert stats["new_rows"] == 40          # 20 个时刻 × A/B 两通道
    assert db.p5_stats(face)["rows"] == 40
    assert db.p5_last_ts(face) == times[-1].strftime("%Y-%m-%d %H:%M:%S")

    # 重复导入：只覆盖同一 (时刻, 通道)，不新增行
    again = import_excel_dir(tmp_path / "excel", db, tiny_cfg, log=lambda *_: None)
    assert again["new_rows"] == 0 and again["overwritten"] == 40
    assert db.p5_stats(face)["rows"] == 40

    grid, A = db.p5_matrix(face, "A")
    assert A.shape == (20, 4)
    assert np.all(np.diff(grid) == np.timedelta64(5, "m"))
    assert A[0, 0] == 30.0 and A[-1, -1] == 30.0 + 19 + 3
    assert p5_summary(db, tiny_cfg)["covered"]


def test_negative_value_becomes_nan(tiny_cfg, tmp_path):
    _write_excel(tmp_path / "excel", "压力数据A", negative=True)
    _write_excel(tmp_path / "excel", "左后压力数据A", negative=True)
    db = Db(tiny_cfg.db_path)
    face = tiny_cfg.face.id
    stats = import_excel_dir(tmp_path / "excel", db, tiny_cfg, log=lambda *_: None)
    assert stats["missing_A"] == 20 and stats["missing_B"] == 20     # 每个时刻的第 1 架
    _, A = db.p5_matrix(face, "A")
    assert np.isnan(A[:, 0]).all()
    assert np.isfinite(A[:, 1]).all()


def test_missing_row_is_filled_on_grid(tiny_cfg, tmp_path):
    """导出的 Excel 中间缺 5 分钟也要补成连续网格，否则 pb_hgb 的 _time_ns 会拒绝。"""
    times = _write_excel(tmp_path / "excel", "压力数据A", skip_row=5)
    _write_excel(tmp_path / "excel", "左后压力数据A")
    db = Db(tiny_cfg.db_path)
    face = tiny_cfg.face.id
    stats = import_excel_dir(tmp_path / "excel", db, tiny_cfg, log=lambda *_: None)
    assert stats["times"] == 20
    grid, A = db.p5_matrix(face, "A")
    assert len(grid) == 20
    assert np.all(np.diff(grid) == np.timedelta64(5, "m"))
    assert np.isnan(A[5]).all()              # 缺的那一行补成 NaN，而不是压缩时间轴
    assert np.isfinite(A[6]).all()
    assert pd.Timestamp(grid[0]) == times[0]
    assert pd.Timestamp(grid[-1]) == times[-1]


def test_pair_is_aligned_and_gap_filled(tiny_cfg):
    """A/B 共用一条时间轴：只写了 A 的时刻在 B 里是 NaN，5 分钟步长保持连续。"""
    db = Db(tiny_cfg.db_path)
    face = tiny_cfg.face.id
    db.upsert_p5(face, [
        {"ts": "2026-01-01 00:00:00", "channel": "A", "values": [1, 2, 3, 4]},
        {"ts": "2026-01-01 00:10:00", "channel": "A", "values": [2, 3, 4, 5]},
    ])
    times, A, B = db.p5_pair(face)
    assert len(times) == 3                   # 00:00 / 00:05 / 00:10
    assert np.all(np.diff(times) == np.timedelta64(5, "m"))
    assert np.isnan(A[1]).all()
    # 缺 B 通道时用 A 的宽度填 NaN（不能再返回宽度 0，否则会报“形状必须相同”）
    assert B.shape == A.shape == (3, 4)
    assert np.isnan(B).all()
    assert A[2, 0] == 2.0
