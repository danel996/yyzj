"""测试使用临时 var 目录和小模型参数，不影响 var/ 下的正式数据。"""
import shutil

import pytest

from yyzj.config import ROOT, load_config


@pytest.fixture(scope="session")
def cfg(tmp_path_factory):
    var = tmp_path_factory.mktemp("var")
    c = load_config(ROOT / "config.toml", overrides={
        # 测试固定走旧单工作面路径，不受开发机 configs/faces 影响
        "app": {"faces_dir": str(var / "no-faces")},
        "paths": {"var_dir": str(var)},
        "source": {"url": f"sqlite:///{var.as_posix()}/sim_remote.db"},
        "simulator": {"url": f"sqlite:///{var.as_posix()}/sim_remote.db"},
        # 小模型 + 小窗口：422 刀留出 10 刀验证；hybrid 下部分仿真刀会进待审，
        # 触发阈值取 3 保证“审核通过的刀已足够训练”这一条件稳定成立；积压阈值取 2 便于构造
        # 抽样/回归/偏差升级会引入不确定性，基础流水线测试显式关闭；专项测试单独覆盖。
        "train": {"rf_trees": 10, "rf_max_depth": 8, "lstm_units": 4, "lstm_epochs": 1,
                  "finetune_epochs": 1, "refit_epochs": 0, "batch_size": 2048,
                  "holdout_cuts": 10, "train_every_n_cuts": 3, "promote_min_rounds": 2},
        "review": {"pending_block_alert": 2, "sample_rate": 0, "escalate_on_regression": False,
                   "dev_supports": 0},
    })
    yield c
    shutil.rmtree(var, ignore_errors=True)


@pytest.fixture(scope="session")
def bootstrapped(cfg):
    from yyzj.storage.db import Db
    from yyzj.trainer.core import bootstrap
    db = Db(cfg.db_path)
    bootstrap(cfg, db, log=lambda *_: None)
    return db
