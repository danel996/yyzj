# 矿压 PINN 单文件预测包

本包只包含运行矿压预测所需的文件：

```text
MiningPressurePINN_singlefile_package/
├─ main.py                   # 算法核心 + 预测 + 评价指标
├─ requirements.txt
├─ install_deps.bat          # 首次安装依赖
├─ run_predict.bat           # 运行预测
├─ artifacts/cache/          # 3 个集成权重
└─ outputs/                  # 运行后生成预测结果与指标
````
数据统一读取仓库根目录的 `../../datas/40109总推进距离矿压数据.xlsx`（宽表），
也可用 `--data` 指向长表 `40109总推进距离矿压数据集.xlsx`；本目录不再复制数据文件。

> 平台运行时按工作面 profile 的 `history_xlsx` 和该面数据库训练/导入；固定 40109 路径只用于
> 独立脚本示例。PINN 需要与工作面匹配的预训练包，缺少时应在 profile 的 `algorithms` 中禁用。
## 独立开发/测试

在 `algorithms/pinn/` 目录下任选一种方式；`main.py` 是带 `if __name__ == "__main__"`
的独立脚本，直接运行即可预测/训练。

```bat
REM pixi（推荐）
pixi install
pixi run

REM 或 venv
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

## 运行方法

1. 安装 Python 3.10 或更高版本（本包在 Python 3.14 上测试）。
2. 双击 `install_deps.bat`，等待依赖安装完成（首次会下载 PyTorch，约几分钟）。
3. 双击 `run_predict.bat`，或在命令行运行：

````powershell
python main.py
````
## 输出

运行后在 `outputs/` 生成：

- `mining_pressure_predictions.csv`
- `mining_pressure_predictions.xlsx`
- `metrics.json`

控制台同时打印：

- MAE、RMSE、P10/P20/P30
- AE_P10/P50/P90
- ACI 区间 PICP、MPIW
- PDE 残差 RMS
- 预测结果预览

当前 3-seed 集成结果：MAE **3.7115 MPa**、RMSE **5.4192 MPa**、P10 **57.26%**、P30 **95.78%**、PICP(ACI 80%) **78.7%**。

## 说明

- `main.py` 默认读取 `../../datas/40109总推进距离矿压数据.xlsx`（宽表/长表自动识别，
  可用 `--data <xlsx>` 覆盖）；宽表无法推断几何时用 `--spacing/--step` 指定。
  权重缓存仍在本目录下的 `artifacts/cache`。
- 默认使用 CPU 即可完成预测；若安装了 CUDA 版 PyTorch，会自动使用 GPU。
- 重新运行会覆盖 `outputs/` 中的同名结果文件。

## 重新训练

如果更换了数据集，需要重新训练 3 个种子（默认 tag=rawtarget）：

```powershell
python main.py --mode train --tag newdata --overwrite --data ..\..\datas\40109总推进距离矿压数据.xlsx
```

提速后的默认参数：

- Adam `--epochs 60`、`--patience 20`（验证损失不再改善即早停）；
- `--batch 1024`、`--lr 8e-4`；
- `--n-pde 128`、`--pde-every 2`（PDE 隔步，损失按 2 放大）；
- L-BFGS `--lbfgs-outer 5` 外层（原为 4096 配点跑满 8 轮）；
- `--jobs 0` 自动按成员并行（`--jobs 1` 串行）；`--no-cache` 可跳过预处理缓存；
- 其余参数可用 `python main.py --help` 查看。

先测速再训练（不写权重）：

```powershell
python main.py --mode bench --bench-epochs 3
```

训练完成后会立即在同一份数据上输出预测结果和指标。CPU 训练较慢；有 NVIDIA GPU 时安装 CUDA 版 PyTorch 会自动加速。
