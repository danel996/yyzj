"""测试使用临时 var 目录和小模型参数，不影响 var/ 下的正式数据。"""
import shutil

import pytest

from tests._util import load_test_config


@pytest.fixture(scope="session")
def cfg(tmp_path_factory):
    base = tmp_path_factory.mktemp("case")
    c = load_test_config(base, overrides={
        # 小模型 + 小窗口：422 刀留出 10 刀验证；hybrid 下部分测试刀会进待处理，
        # 触发阈值取 3 保证“审核通过的刀已足够训练”这一条件稳定成立；积压阈值取 2 便于构造
        # 抽样/回归/偏差升级会引入不确定性，基础流水线测试显式关闭；专项测试单独覆盖。
        "train": {"rf_trees": 10, "rf_max_depth": 8, "lstm_units": 4, "lstm_epochs": 1,
                  "finetune_epochs": 1, "refit_epochs": 0, "batch_size": 2048,
                  "holdout_cuts": 10, "train_every_n_cuts": 3, "promote_min_rounds": 2},
        "review": {"pending_block_alert": 2, "sample_rate": 0, "escalate_on_regression": False,
                   "dev_supports": 0},
    })
    yield c
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture(scope="session")
def bootstrapped(cfg):
    from yyzj.core import data
    from yyzj.core.history_import import import_history
    from yyzj.storage.db import Db
    from yyzj.trainer.core import bootstrap
    db = Db(cfg.db_path)
    # 新流程：历史由“上传即入库”写入；bootstrap 只训练，不再读 xlsx。
    if db.max_cut(cfg.face.id) == 0:
        table, info = data.load_history_file(
            cfg.path(cfg.face.history_xlsx),
            n_supports=int(cfg.face.n_supports),
            support_spacing_m=cfg.face.support_spacing_m,
        )
        import_history(cfg, db, table, info, log=lambda *_: None)
    bootstrap(cfg, db, log=lambda *_: None)
    return db
