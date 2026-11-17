# PINN 训练提速与平台内训练接入方案

> 状态：**A/B/C 组已实施（2026-11-16）**；3-seed 全量重训已通过并替换交付权重。
> B4 仅在离线脚本启用，平台由 worker 子进程隔离；仅剩 C2 的 ETA 细化。
> 预测口径（raw target / causal input / 8×5 窗口 / 集成 / conformal 区间）保持不变。
> 落地位置：仓库 `docs/PINN训练提速方案.md`。

## 0. 本次更新（2026-11-16）

先按当前工作区核对现状（4 处与初版方案不同），随后实施 A/B/C 组：

| 变化 | 处理 |
| --- | --- |
| 平台内训练已落地：`PinnGeometry` + `train_face` / `refit_face` + `auto_train=True` + `PinnCfg` | 原 §4「平台接入设计」改为 §4「现状与剩余改造」 |
| 训练调度改为 worker 子进程（`yyzj/trainer/runner.py`），每个算法一个进程 | B4「PINN 内部多进程」仅在离线脚本启用 |
| 离线数据源变化：长表 `datas/40109总推进距离矿压数据集.xlsx` 已不在工作区 | A0：`--data` 默认读宽表，`--mode train` 恢复可运行 |
| `plugin.refit` 由 no-op 改为真训练，`train_face` 忽略 `base/mode` | A5/A6：默认不 refit，finetune 从冠军权重热启动 |

## 1. 背景与目标

PINN 有两种训练形态：

| 形态 | 入口 | 现状 | 目标 |
| --- | --- | --- | --- |
| 离线训练（交付权重） | `python PINN/main.py --mode train` | A/B 组后 3 seed 实测 **≈ 1.6 min**（`--jobs 3`）；改造前约 45 min | ≤ 6 min（≥ 8×） |
| 平台内训练 | `trainer` worker / `POST /train` | 已支持 full / finetune；A/B 组后 1 成员 50 epoch 早停，bootstrap 约 1–2 min，finetune 约 20–40 s | 40109 规模：bootstrap ≤ 3 min、full ≤ 4 min、finetune ≤ 90 s |

硬约束：

- 测试集精度不退化：MAE ≤ 3.85 MPa（本次重训 3.7115，旧交付 3.7230）、
  RMSE ≤ 5.6 MPa（5.4192，旧 5.4236）、`PICP_aci80` 75–85%（78.7%）。
- 不改变对外契约：`PinnBundle` 版本包结构（`member_*.pt / scaler.joblib / meta.json`）、
  推理接口 `predict_for_cut` / `predict_horizons` 不变。
- 不引入新的运行时依赖（只用已安装的 `torch / numpy / pandas / scipy / scikit-learn`）。

## 2. 现状实测

测量环境：20 核 CPU、无 CUDA、PyTorch 2.5.1（CPU 版）、Python 3.10.9；
数据为 40109 长表（422 刀 × 172 架），即当时仓库内的
`datas/40109总推进距离矿压数据集.xlsx`。该文件现已从工作区移除，数值仍可作为基准
（宽表 `datas/40109总推进距离矿压数据.xlsx` 剩余，可由 `yyzj/core/data.py:load_history_file` 读取）。

### 2.1 数据规模

| 项 | 值 |
| --- | --- |
| 清洗后记录 | 72,584 → 71,034（剔除 p ≤ 0 共 1,550 条） |
| 网格（推进断面 × 支架位） | 422 × 172 |
| 样本数（8×5 窗口 + 9 工程特征） | 69,552，输入 49 维 |
| 四段切分 train/valid/cal/test | 41,160 / 7,056 / 7,056 / 14,280 |
| batch=512 时每轮步数 | 81 |

平台按面训练的数据量取决于该面审核通过刀数，通常显著小于 422 刀
（例如 200 刀 × 168 架 ≈ 32,000 样本，单轮步数约为 40109 的一半）。

### 2.2 单步与单轮成本

| 配置 | 单步耗时 | 说明 |
| --- | --- | --- |
| 仅数据项（batch 512） | ~22 ms | MSE/NLL 前反向 |
| 数据项 + PDE 残差（256 配点，二阶自动微分） | ~77 ms | **PDE 占 65–70%** |
| PDE 配点 256 → 128 | ~57 ms | −26% |
| PDE 每 2 步算一次（256 配点） | ~48 ms | −38% |
| 128 配点 + 隔步 | ~39 ms | −50% |
| CPU bf16 autocast | ~1748 ms | **不可用，必须禁用** |

| 配置 | 单轮耗时 |
| --- | --- |
| batch 512 / 128 配点 | 4.7–6.1 s |
| batch 1024 / 128 配点 / 隔步 | 3.8 s |
| batch 2048 / 128 配点 / 隔步 | 2.5 s |

本轮 `--mode bench` 实测（3 epoch，40109 全量 69,552 样本，20 核 CPU）：

| 配置 | s/epoch | 相对 baseline |
| --- | --- | --- |
| baseline：batch 512 / n_pde 256 / 每步 PDE | 4.69 | 1.00× |
| B1：PDE 隔步（pde_every=2） | 2.90 | 0.62× |
| B1+B2：再加 n_pde 128 | 2.38 | 0.51× |
| B1+B2+B3：batch 1024 + lr 8e-4 | **1.53** | **0.33×** |

| 项 | 现状 | 备注 |
| --- | --- | --- |
| L-BFGS 单轮外层（PDE 跑满 4096 样本） | 8.4 s | 外层固定 8 轮 → ~67 s/成员 |
| L-BFGS 单轮外层（PDE 只用 256 配点） | 2.15 s | 与 Adam 阶段口径一致 |
| 线程数 14 → 4 的单步退化 | +10% | 说明多进程并行可行 |

### 2.3 早停浪费（最关键证据）

读取已交付的 `PINN/artifacts/cache/ens_member_rawtarget_*.pt` 中保存的 `hist`：

| 成员 | 实际 epoch | 最优 epoch | 最优 val | epoch 100 的 val |
| --- | --- | --- | --- | --- |
| 0 | 111 | **11** | 0.5818 | 0.9422 |
| 1 | 120 | **20** | 0.5813 | 0.9347 |
| 2 | 113 | **13** | 0.5834 | 0.9537 |

结论：**有效训练只有前约 20 轮**，之后验证损失单调变差（过拟合）。
当前离线脚本 `epochs=200`、`patience=100`，实际跑到 111–120 轮才触发早停，
其中 90 多轮完全不产出更好的权重——最终模型取 best checkpoint，砍掉这些轮次
对精度几乎没有影响。

平台侧 `PinnCfg.epochs=50`、`patience` 改造前硬编码 100，在 50 轮内不会触发早停，
即每次训练都跑满 50 轮；A1 已统一为 `patience=20`。

### 2.4 其它已确认的浪费

以下为改造前状态，均已在 A/B/C 组修掉：

- `Trainer.train_lbfgs()` 的 PDE 残差直接跑在 4096 个样本上（Adam 阶段只有 256 配点），
  外层固定 8 轮（`PINN/main.py:815`），单轮 8.4 s；平台训练同样走这条路径。
  **A2 已改为 `n_pde` 配点 + `lbfgs_outer` 5 轮**。
- 离线 `run_train()` 训练结束后调用 `run_predict()`，后者重新 `preprocess()`（重读数据 +
  重建 7 万样本），白花数秒（`PINN/main.py:1250`）。**A3 已改为复用内存数组**。
- 离线 `preprocess()` 每次运行都重新读表并重建网格，无缓存（`PINN/main.py:175`）。
  **A4 已加 npz 缓存**。
- `build_samples()` 是 Python 双层循环（414 × 168 ≈ 7 万次），每次调用 1–2 s
  （`PINN/main.py:293`）。**C1 已向量化**。
- 平台 `train_initial()` 训练 80% 刀后，又用全量数据 `_refit()` 一次
  （`yyzj/trainer/core.py:279`）；`train_once()` 通过比较后同样再 refit
  （`yyzj/trainer/core.py:375`）。改造前 PINN 的 refit 是全量重训，成本翻倍；
  **A5 已改为默认 `refit="none"`**。
- `PINN/adapter.py:261 train_face()` 改造前忽略 `mode/base`：finetune 与 full 走完全相同的
  训练；**A6 已改为从冠军权重热启动 8 轮**。

### 2.5 初版方案落地状态

| 原条目 | 状态 | 说明 |
| --- | --- | --- |
| A0 离线数据源 | **已实施** | `--data` + `load_history_file`，宽表/长表自动识别 |
| A1 epochs/patience | **已实施** | 离线默认 60/20；平台 `PinnCfg.patience=20` |
| A2 L-BFGS 降配点 | **已实施** | PDE 用 `n_pde` 配点，外层默认 5（`--lbfgs-outer`） |
| A3 复用内存评估 | **已实施** | `run_train` 直接复用内存中的数组评估，不再二次 `preprocess` |
| A4 preprocess 缓存 | **已实施** | `artifacts/cache/preproc_*.npz`，键含文件 stat 与全部参数 |
| A5 refit 策略 | **已实施** | `cfg.pinn.refit="none"` 默认不补训，`"light"` 可补 3 轮 |
| A6 finetune 微调 | **已实施** | 从冠军权重热启动，默认 8 轮，L-BFGS 外层 2 |
| B1 PDE 隔步 | **已实施** | `pde_every=2`，损失按 2 放大 |
| B2 128 配点 | **已实施** | `n_pde` 默认 128 |
| B3 batch 1024 | **已实施** | `batch=1024`、`lr=8e-4` |
| B4 成员进程并行 | **已实施（仅离线）** | `--jobs`，spawn 进程池；平台仍由 worker 子进程隔离 |
| C1 向量化 build_samples | **已实施** | `sliding_window_view`，与旧循环逐元素一致 |
| C2 阶段耗时/ETA | 部分 | `train_seconds`/`bench` 已做；worker 进度 ETA 未做 |
| C3 `--mode bench` | **已实施** | 固定轮数测速，不写权重 |
| C4 禁用 CPU AMP | **已实施** | 代码注释明确禁用（bf16 慢 20 倍） |
| 原 §4 平台接入 | **已实施** | 实现与初版设计不同：几何对象化、按面训练、refit 策略可配 |

## 3. 提速方案（剩余项）

### 3.1 A 组：零精度损失 / 恢复可用性

| 编号 | 改动 | 位置 | 预期收益 |
| --- | --- | --- | --- |
| A0 | 离线脚本数据源改为 `--data <xlsx>`（默认宽表 `40109总推进距离矿压数据.xlsx`，几何可用 `--spacing/--step` 覆盖），复用 `yyzj.core.data.load_history_file`，支持 wide/long | `PINN/main.py:62,175` | 恢复离线训练；消除对已删除长表的依赖 |
| A1 | 离线 `epochs 200→60`、`patience 100→20`；平台 `PinnCfg` 增加 `patience=20` 并透传 | `PINN/main.py:1190,1255`、`yyzj/config.py:211` | −60% 训练轮数 |
| A2 | L-BFGS 的 PDE 项改用 `n_pde` 配点（默认 128），外层 8→5 | `PINN/main.py:815` | 67 s → ~11 s/成员 |
| A3 | 离线训练后复用内存中的 `grid/X/y` 评估，去掉二次 `preprocess` | `PINN/main.py:1250` | −5–10 s/次 |
| A4 | 离线 `preprocess()` 结果缓存为 npz（键 = 文件 stat + 预处理参数 + 几何） | `PINN/main.py:175` | −5–10 s/次 |
| A5 | 平台 `refit` 改为**不重训**（恢复初版 §4.3 的策略）：训练通过后直接保存 Adam 阶段 best checkpoint | `PINN/adapter.py:296`、`PINN/plugin.py:21` | 平台训练成本减半 |
| A6 | 平台 finetune 真正微调：从 `base` 载入权重，跑 `pinn_finetune_epochs` 轮，跳过 L-BFGS 或只跑 2 轮外层 | `PINN/adapter.py:261` | 配合 A5，finetune 从 6–8 min 降到 ~1 min |

A1 的风险最低：checkpoint 选择逻辑不变（仍按验证损失取最优），只是更早结束。

A5 的取舍：不 refit 意味着上线模型只见过训练段（bootstrap 为前 80% 刀，finetune 为
holdout 之前的数据），验证指标不受影响；如果现场反馈“新数据拟合滞后”，把
`cfg.pinn.refit` 改为 `"light"`（在全部数据上只跑 3 个 epoch、不跑 L-BFGS），
而不是恢复全量重训。

> 实施状态：A 组、B 组、C 组均已落地（2026-11-16）。B4 只在离线脚本启用；
> 平台侧由 `yyzj/trainer/runner.py` 的 worker 进程隔离。C2 仍缺 worker 进度 ETA。

### 3.2 B 组：训练循环吞吐（小幅改数值，需 A/B 验证）

| 编号 | 改动 | 预期收益 | 备注 |
| --- | --- | --- | --- |
| B1 | PDE 残差每 `pde_every` 步计算一次，权重乘 `pde_every` 保持等效 | −35% 单步 | 默认 2；`1` 可完全回到原行为 |
| B2 | PDE 配点 `n_pde 256→128` | −26% 单步 | 与 B1 叠加约 −50% |
| B3 | batch 512→1024（lr 线性缩放） | −35% 单轮 | 需确认精度；不达标回退 512 |
| B4 | **仅离线脚本**：3 个集成成员按进程并行，每进程 `cpu//jobs` 线程 | **2.5–3× 墙钟** | 已实测 jobs=2 冒烟通过；平台侧由 worker 进程隔离，无需再开 |

并行实现要点（离线脚本）：

- 成员训练抽成模块级函数 `train_member(args)`，参数为纯 dict + numpy 数组，可 pickle；
- `ProcessPoolExecutor(max_workers=jobs)`；`jobs=0` 时按 `min(members, cpu//4)` 自动；
- 子进程内 `torch.set_num_threads(max(1, cpu//jobs))`；
- Windows 用 spawn，依赖 `main.py` 已有的 `if __name__ == "__main__"` 守卫；
- 低配机 `--jobs 1` 回退为串行，行为与现在一致；
- **平台侧不经过 `run_train`**：worker 只调用 `adapter.train_face → train_from_grid`，
  不会嵌套进程池；不要在该路径新增 `--jobs`。

### 3.3 C 组：工程化

| 编号 | 改动 | 位置 |
| --- | --- | --- |
| C1 | `build_samples()` 用 `sliding_window_view` 向量化（严格保持行主序） | `PINN/main.py:293` |
| C2 | 日志/任务进度补阶段耗时与 ETA；`info` 记 `train_seconds`、`members`、`epochs`、`pde_*` | `PINN/main.py:1038`、`PINN/adapter.py:261` |
| C3 | 新增 `--mode bench`：固定轮数/成员数测速，不写权重 | `PINN/main.py:1388` |
| C4 | 显式禁用 CPU AMP（bf16 实测慢 20 倍），代码和 README 都写明 | `PINN/main.py` |

### 3.4 离线 CLI 默认值

```text
--mode {predict,train,bench}   默认 predict
--tag rawtarget                权重 tag
--data datas/40109总推进距离矿压数据.xlsx   离线数据源（wide/long 自动识别）
--spacing 1.75                 支架间距 m（宽表无法推断时用）
--step 0.865                   每刀推进距离 m（宽表无法推断时用）
--members 3                    集成成员数
--epochs 60                    Adam 轮数上限
--patience 20                  早停耐心
--batch 1024                   批大小
--lr 8e-4                      学习率
--n-pde 128                    PDE 配点数
--pde-every 2                  每多少步算一次 PDE
--lbfgs-outer 5                L-BFGS 外层轮数
--jobs 0                       成员并行进程数（0=自动；平台 worker 内为 1）
--bench-epochs 3               bench 模式轮数
--no-cache                     忽略预处理缓存
--seed0 42 --device auto --overwrite
```

### 3.5 平台配置（`PinnCfg`，按面可覆盖）

已存在：`history=8`、`half_w=2`、`members=1`、`epochs=50`、`min_cuts=100`、
`device="cpu"`、`migrate_pretrained=False`。

已新增（2026-11-16）：

| 键 | 默认 | 含义 |
| --- | --- | --- |
| `patience` | 20 | Adam 早停耐心（改造前硬编码 100，等于永不早停） |
| `finetune_epochs` | 8 | finetune 微调轮数 |
| `n_pde` | 128 | PDE 配点数（Adam 与 L-BFGS 共用） |
| `pde_every` | 2 | PDE 残差每多少步计算一次 |
| `batch` | 1024 | 批大小 |
| `lr` | 8e-4 | 学习率 |
| `lbfgs_outer` | 5 | L-BFGS 外层轮数（finetune 固定 2） |
| `refit` | `"none"` | `none` / `light`（light = 全部数据补 `refit_epochs` 轮） |
| `refit_epochs` | 3 | light 补训轮数 |

默认值仍以“现场 CPU 上 1 成员优先速度”为原则；需要精度时在“更多操作 → 算法参数”调大
`members/epochs`，不必改代码。

## 4. 平台内训练：现状与剩余改造

### 4.1 现有链路

```text
run.py trainer bootstrap / POST /train
        └─ yyzj.trainer.runner           # 每算法一个子进程，SlotLimiter 控并发
             └─ python -m yyzj.trainer worker --algorithm PINN
                  ├─ train_initial：ctx = adapter.build_ctx(cfg, db, cuts)   # 含 geometry
                  │     └─ plugin.train → adapter.train_face(first=80%刀)
                  │           └─ pinn.train_from_grid(...)                   # Adam + L-BFGS
                  │     └─ plugin.evaluate → adapter.evaluate_on             # holdout 指标
                  │     └─ plugin.refit → adapter.refit_face                 # 默认 none：直接沿用权重
                  ├─ train_once（finetune/full）：train_face → evaluate → refit_face
                  └─ _smoke：版本包校验 + 一次 predict_for_cut
```

### 4.2 与初版方案的差异

| 初版设计 | 当前实现 | 处理 |
| --- | --- | --- |
| `train_bundle(cfg, ctx, first, mode, base)` | `train_face(cfg, ctx, first, mode, base)`；finetune 已复用 `base` | A6 已实施 |
| `row_of_cut` 修正网格行号错位 | 未实现；`train_face` 用 `first` 截断网格行 | 训练侧已安全；评估仍用 `ctx` 行号，需确认 `evaluate_on` 口径 |
| `refit` 保持 no-op | `cfg.pinn.refit` 可配，默认 `none`，`light` 为补训 | A5 已实施 |
| 3 成员默认 | `members=1`（按面可调） | 保持 1 为默认，精度不足时调大 |
| PINN 内多进程并行 | 平台已按算法进程隔离 | B4 只在离线脚本启用 |

### 4.3 剩余改造清单

1. ~~`train_face` finetune 复用 `base`~~（已实施：`finetune_epochs` + L-BFGS 2 轮）。
2. ~~`refit_face` 按 `cfg.pinn.refit` 返回原模型或 light 补训~~（已实施）。
3. ~~`train_from_grid` 增加 `patience/n_pde/lbfgs_outer` 等形参~~（已实施；`batch/lr/pde_every`
   留待 B 组）。
4. 进度与日志：worker 的 `progress("epoch", ...)` 已可用，`info` 已记 `train_seconds`；
   `elapsed/eta` 与完成消息耗时仍待补（C2）。
5. ~~`info` 记录训练成本~~（已实施：`train_seconds/epochs/patience/n_pde/lbfgs_outer/
   warm_start/mode` 写入版本 `meta.json`）。

### 4.4 守护进程与并发影响

- 平台训练已按算法隔离到独立 worker，并设置 `BELOW_NORMAL_PRIORITY_CLASS`，
  不会像旧设计那样阻塞同进程内的其它算法轮询。
- PINN 仍是单算法中最长的任务：默认 `parallel_training=False`（同任务串行）时，
  一个面的 bootstrap 时长基本由 PINN 决定。
- 因此 §5 的平台目标按“PINN 单独跑”估算；若启用 `parallel_training=True`，
  PINN 与其它算法抢 CPU，应按 `runner.parallel_plan()` 的线程数复核。

## 5. 预期收益

### 5.1 离线 3-seed（交付权重）

单 seed 实测（40 epoch 上限 / patience 15 / 含 L-BFGS；**不是最终 60 epoch 验收**）：

| 配置 | 单 seed 墙钟 | 相对 baseline |
| --- | --- | --- |
| A 组 | 230 s | 1× |
| A+B1+B2 | 49 s | ~4.7× |
| A+B1+B2+B3 | 39 s | ~5.9× |
| +B4（3 进程并行） | 约 15–20 s（含进程启动） | ~12–15× |

3-seed 估算：A 组约 11–12 min；A+B1+B2+B3 串行约 2 min；开启 `--jobs 3` 约 1–1.5 min。
最终 60 epoch / 3 seed / `--jobs 3` 实测 **≈ 1.6 min**，MAE **3.7115**、RMSE **5.4192**，
交付权重已替换（见 §6.1）。

### 5.2 平台按面训练

假设该面 200 刀、168 架（约 3.2 万样本，单轮 2.5–3.5 s），1 成员；
40109 全量（71k 样本）一栏作为上限参考。

| 场景 | 改造前估算 | 改造后目标 | 40109 规模目标 |
| --- | --- | --- | --- |
| bootstrap（80% 训练 + refit） | 6–8 min | **≤ 2 min** | ≤ 3 min |
| full（挑战者，训练 + refit） | 6–8 min | ≤ 2 min | ≤ 4 min |
| finetune（训练 + refit） | 6–8 min | **≤ 60 s** | ≤ 90 s |

说明：

- 现状单次训练 = 50 epoch × 2.5–3.5 s + L-BFGS ~67 s ≈ 3–4 min；
  `train_initial` / `train_once` 之后还会 refit 一次，合计约 6–8 min。
- 已实施的 A/B 组：bench 实测 1.53 s/epoch（40109 全量），早停约 25–30 epoch +
  L-BFGS 11 s ≈ 1 min/次；finetune 只跑 8 epoch，约 15–25 s，且默认不 refit。
- 这些数字需在目标机器上实测回填；`info.train_seconds` 已写入版本 `meta.json`，
  可直接从训练日志/版本信息读取；也可用 `--mode bench` 现场复测。

## 6. 验收标准

### 6.1 精度门槛（3 seed 全量重训后）

| 指标 | 门槛 | 本次 3-seed 重训 | 旧交付 |
| --- | --- | --- | --- |
| MAE | ≤ 3.85 MPa | **3.7115** | 3.7230 |
| RMSE | ≤ 5.6 MPa | **5.4192** | 5.4236 |
| `PICP_aci80` | 75–85% | **78.7%** | ~80% |
| 扩散系数 D | 0.3–0.6 | 0.530–0.544 | 0.39–0.43 |
| 训练墙钟（3 seed） | ≤ 6 min | **≈ 1.6 min**（jobs=3） | ~45 min |

平台侧另加：bootstrap/full 的 `holdout_mae` 与改造前同一批刀相比不劣化超过 2%。

本轮 1-seed 短训练实测（40 epoch 上限、patience 15）：

| 配置 | MAE | RMSE |
| --- | --- | --- |
| A 组（baseline 训练参数） | 3.8036 | 5.4917 |
| A+B1+B2 | 3.7789 | 5.5237 |
| A+B1+B2+B3 | 3.7996 | 5.5214 |

三者都在门槛内，但 CPU 多线程归约存在进程间抖动，**最终验收仍以 3-seed、60 epoch
全量重训为准**——该重训已完成（MAE 3.7115 / RMSE 5.4192 / PICP 78.7%）。

不达标时的回退顺序：**B4（并行，只影响墙钟）→ B3（batch）→ B2/B1（PDE）**；
A 组为保底项，不参与回退。

### 6.2 单测（`tests/test_pinn_training.py`）

已新增并通过 12 个用例：

1. 宽表 `--data` 加载与清洗（含 `p<=0` 剔除）、`preprocess` 网格几何与 `--spacing/--step`。
2. 数据文件缺失时给出 `--data` 提示。
3. `PinnCfg` 默认值（含 B 组 `n_pde/pde_every/batch/lr`）。
4. finetune 参数与热启动（`base_members/scalers`、训练段截断）。
5. full 不热启动、沿用 `epochs/lbfgs_outer`。
6. `refit=none` 返回原对象、`refit=light` 从当前权重补训。
7. L-BFGS 只对 `n_pde` 个配点求 PDE 残差，外层轮数听 `lbfgs_outer`。
8. 向量化 `build_samples` 与旧双层循环逐元素一致（69,552 样本实测一致）。
9. `preprocess` 缓存命中；数据文件 mtime 变化后缓存失效。
10. `trainer_kwargs` 在训练与 bench 间共享 batch/lr/n_pde/pde_every。
11. `_resolve_jobs` 自动/显式并行数边界。

### 6.3 平台回归

- `python run.py trainer bootstrap --face <id> --algorithm PINN` 生成版本、`_smoke` 通过，
  `holdout_mae` 不劣于改造前。
- 构造“新增审核通过刀”后跑 `trainer once --algorithm PINN --mode finetune`，
  断言生成 `candidate` 版本、版本包文件齐全、`evaluate_on` 的 holdout 指标可复现，
  且耗时 ≤ 90 s。
- 训练过程中取消任务：worker 退出、无残留进程（`tests/test_trainer_jobs.py` 已有取消用例）。

## 7. 实施清单

按优先级：

0. **测试（已完成）**：`tests/test_pinn_training.py` 12 个用例全部通过。
1. **A0（已完成）**：`--data/--spacing/--step`，宽表/长表自动识别。
2. **A1/A2/A5/A6（已完成）**：epochs/patience、L-BFGS 配点与外层、refit 策略、
   finetune 热启动。
3. **B1/B2/B3（已完成）**：PDE 隔步、128 配点、batch 1024 + lr 8e-4；bench 实测
   4.69 → 1.53 s/epoch。
4. **A3/A4/C1/C3/C4（已完成）**：评估复用、npz 缓存、向量化 `build_samples`、
   `--mode bench`、显式禁用 AMP。
5. **B4（已完成，仅离线）**：`--jobs` + spawn 进程池；平台 worker 内始终串行。
6. **C2（部分）**：`train_seconds`、bench 已落地；worker 进度 ETA 待补。
7. 文档（已完成）：`README.md`、`PINN/README.md` 已同步参数与数据源。
8. **`preproc_*.npz` 已加入 `.gitignore`**。
9. **已完成**：3-seed / 60 epoch 全量重训（MAE 3.7115、RMSE 5.4192），已替换
   `PINN/artifacts/cache/ens_member_rawtarget_{0,1,2}.pt` 与 `ens_eval_rawtarget.npz`，
   并更新 `PINN/README.md` 指标。

## 8. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| `CosineAnnealingLR(T_max=epochs)` 随轮数变化 | 收敛轨迹与旧权重不同 | 必须重训；用 6.1 门槛验证，不接受直接沿用旧 cache |
| 早停验证段与 holdout 重叠 | 指标偏乐观 | 早停只用训练段最后 15% 行，holdout 完全不参与训练 |
| 去掉 refit 后模型少看最后一段数据 | 新数据拟合可能滞后 | 默认 `refit=none` 以保速度；现场反馈偏差时切 `light`（3 epoch） |
| 离线并行与平台 worker 并发叠加 | 8 路并发被进一步放大，拖慢大屏 | 平台 worker 内 `jobs=1`；离线 `--jobs` 默认自动且只用于独立脚本 |
| batch 1024 精度不达标 | MAE 超门槛 | 回退 batch 512 / lr 4e-4；B 组按 B1→B2→B3 顺序验证 |
| PDE 隔步改变优化轨迹 | 验证损失更早停止 | 1-seed 实测 MAE 3.78–3.80 在门槛内；最终以 3-seed 验收；必要时 `pde_every=1` 回退 |
| 数据源切换（长表缺失） | 离线训练直接报错 | A0 先行；缓存键包含文件 stat，损坏自动重建 |
| Windows spawn 递归 | 子进程重复训练 | 依赖 `if __name__ == "__main__"` 守卫；worker 本身不启用 `--jobs` |
| 现场 CPU 核数少 | 并行反而变慢 | 离线 `jobs=0` 按 `cpu//4` 计算，至少 1；平台由 `runner.parallel_plan()` 自适应 |
| 平台守护进程被长任务占用 | 其它算法排队 | worker 已进程隔离 + 低优先级；PINN 训练期间日志上报耗时与 ETA |

## 附录 A 基准测试方法（可复现）

```bash
# 数据体检（宽表/长表均可；A0 改造后离线脚本走同一条加载路径）
python -c "from yyzj.core.data import load_history_file; \
t,info=load_history_file('datas/40109总推进距离矿压数据.xlsx'); \
print(info.format, info.n_supports, info.step_m, t.values.shape)"

# 单步成本（数据项 / +PDE / 隔步 / 配点数）
# 见第 2.2 节：直接构造 Trainer 后循环计时

# 端到端测速（改造后）
python PINN/main.py --mode bench --data datas/40109总推进距离矿压数据.xlsx --epochs 3

# 早停证据
python -c "import torch,numpy as np; ck=torch.load('PINN/artifacts/cache/ens_member_rawtarget_0.pt',weights_only=False); \
h=ck['hist']; print(len(h['epoch']), h['epoch'][int(np.argmin(h['val']))])"
```

## 附录 B 原始测量记录

- 3 epoch 实测：22.86 s（7.6 s/epoch，含 gradnorm 与因果统计）。
- 10 步平均：数据项 22 ms、数据+PDE 77 ms、128 配点 57 ms、隔步 48 ms、
  128 配点+隔步 39 ms、bf16 1748 ms。
- 线程数：14 线程 114 ms、7 线程 114 ms、4 线程 125 ms、2 线程 170 ms。
- 单轮：batch 512 6.09 s、batch 1024 + 128 配点 + 隔步 3.77 s、batch 2048 2.54 s。
- L-BFGS 外层：PDE 4096 配点 8.4 s、PDE 256 配点 2.15 s。
- 交付权重 `hist`：epochs 111/120/113，best epoch 11/20/13。
- 以上测量使用已删除的长表 `datas/40109总推进距离矿压数据集.xlsx`；宽表内容相同，
  只是存储形式不同，可用于复现。
