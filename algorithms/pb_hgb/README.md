# PB_HGB 算法说明（物理基线+HGB修正模型）

> 已接入主平台（多工作面）：训练器与服务通过 `algorithms/pb_hgb/plugin.py` 调用，大屏预测面板和
> 曲面面板的算法名称为 `PB_HGB`，版本包为 `hgb.joblib / low.joblib / high.joblib / meta.json`。
> 平台按每个工作面 profile 和该面数据库训练；下面的独立脚本与 5 分钟实验仍可单独运行，
> 其中的 40109 路径只作示例。

## 1. 内容

| 文件 | 内容 |
|---|---|
| `algorithms/pb_hgb/features.py` | 平台训练/推理共用：物理基线（EWMA）+ HGB 修正特征 |
| `algorithms/pb_hgb/models.py` | 平台模型：残差 HGB 点回归 + 0.1/0.9 分位回归 + 共形校准 |
| `algorithms/pb_hgb/plugin.py` / `predictor.py` / `bundle.py` | 平台统一算法接口、下一刀/多曲面推理、版本包读写 |
| `algorithms/pb_hgb/zhijia_forecast.py` | 实验二（报告第6章）：每台支架前方约100 m的压力水平、80%范围、下一刀压力 |
| `algorithms/pb_hgb/zhijia_5min.py` | 实验一（报告第5章）：每台支架5分钟后的压力、80%预测区间、下一步移架预警 |
| `algorithms/pb_hgb/models/` | 实验一的预训练模型和参数：`hgb_final.joblib`、`hgb_quantile.joblib`、`params_5min.json`（`*.joblib` 未纳入 git） |

## 2. 运行环境

```
pip install numpy pandas joblib openpyxl scikit-learn
```

- 实验二只用 numpy、pandas（读 Excel 时用 openpyxl）。
- 实验一的预训练模型训练于 scikit-learn 1.6.1。系统在 1.7.2 下**重新训练**，不直接加载旧 pickle（见第 9 节）。

## 3. 输入数据

- A：“压力数据”通道；B：“左后压力数据”通道。形状都是（时刻数, 支架数），单位 MPa。
- 每 5 分钟一行，按时间先后排列且连续（缺的时刻补一行，压力填 NaN）；缺数据填 NaN 或 -1。
- `times`：每一行的时刻（北京时间），实验一需要。
- 每次调用都传入本工作面开采以来的全部数据。实验一用 `models/` 里已训练好的模型，实验二的参数从数据自动计算，使用时都不需要再训练。

数据来自监测系统导出的 Excel 时，可以用 `load_excel` 读成上面的 `times`、`A`、`B`：

```python
from PB_HGB import zhijia_forecast as zf
times, A, B = zf.load_excel(['压力数据2025-11-01到2025-11-10.xlsx', ...],
                            ['左后压力数据2025-11-01到2025-11-10.xlsx', ...])
```

## 4. 实验二：前方压力水平

```python
table, info = zf.forecast_ahead(A, B)
```

| 输出列 | 含义 |
|---|---|
| 前方压力水平_MPa | 前方约100 m范围内，该支架每刀最大压力（约等于末阻力）的预测平均值 |
| 范围下限_MPa、范围上限_MPa | 80%预测范围：每刀最大压力大约80%的情况落在这个范围内 |
| 下一刀压力_MPa | 下一刀该支架最大压力的预测值 |

info：当前推进位置、参与统计的刀数、时效修正系数。参数 `dwell_min` 为每刀预计停留时间（默认60分钟），停得越久预测值越高。

## 5. 实验一：5分钟后的压力和移架预警

```python
from PB_HGB import zhijia_5min as z5
table5, info5 = z5.predict_next(A, B, times)
```

| 输出列 | 含义 |
|---|---|
| 当前压力_MPa | 最近2小时内最后一个有效读数 |
| 预测压力_MPa | 下一个时刻（5分钟后）的压力预测值 |
| 区间下限_MPa、区间上限_MPa | 80%预测区间 |
| 移架概率 | 下一步（5分钟内）本架移架的概率 |
| 移架预警 | 移架概率 ≥ 0.5 时为 True（阈值可用参数 warn 修改） |

info5：数据最后时刻、预测时刻、移架预警的支架、最近2小时无数据的支架（这些支架没有预测值）。

回看历史时，只传入到某一时刻为止的数据即可；`z5.predict_at(A, B, times, ts)` 可以一次算多个时刻。

## 6. 实时使用

- 实验一：每来一行新数据（每5分钟）调用一次 `predict_next`。172架、2个月的数据一次约2秒（主要是从头递推各支架的移架循环状态）；模型只在第一次调用时读入。
- 实验二：每割完一刀或每隔一段时间（例如1小时）调用一次 `forecast_ahead`，一次不到1秒。正在割的这一刀自动不计入；工作面推进20 m以后、再积累20刀以上才能给出结果。
- 两个模块都只用调用时刻及以前的数据。读 Excel 的时间另计。

## 7. 精度（40109工作面，一次性检验）

实验一（测试段2025-12-10至12-30，其中12-21起停产）：

- 5分钟后压力：平均绝对误差0.405 MPa；生产期0.705 MPa，比直接用当前值降低29%。平稳时误差约0.25 MPa，本架降架移架那一步约5.8 MPa。
- 80%预测区间：生产期实际覆盖率80.5%，平均宽度1.98 MPa；压力突变的那一步覆盖率明显偏低。
- 移架预警（概率≥0.5）：生产期精确率75.3%、召回率58.7%，全工作面平均每小时误报约16次。

实验二（停产前最后100 m）：

- 每台支架前方100 m平均压力水平的预测误差1.31 MPa，80%预测范围的实际覆盖率81.3%。
- 下一刀压力：平均绝对误差3.88 MPa，相对误差小于20%的占89.2%。
- 压力水平和范围可以较好预测；单独某一刀的起伏和来压的具体位置难以预测。

报告中的GRU、MSAGNN等深度学习模型没有放进来：需要另装PyTorch，与HGB组合也只把误差从0.405降到0.401 MPa。第6章的“物理+数据模型”外推只比实验二的方法好约1.5%，也没有放进来。

## 8. 注意

- 实验一的模型用40109工作面（172架）2025年11—12月的数据训练，特征里含支架号，只适用于这个工作面和这套监测数据；支架数不同会报错，用于其他工作面需要重新训练。
- 实验二的参数从传入的数据自动计算；支架数不同时按比例取中部支架，截深用 `jie_m` 参数（默认 0.865 m）。
- 输出的压力单位都是MPa。

## 9. 平台接入（多工作面）

- 首次训练：`python run.py trainer bootstrap --face <id> --algorithm PB_HGB`；训练器守护进程发现该算法没有 active 版本时也会自动补训。
- 版本包：`var/faces/<id>/models/vNNNN/` 下的 `hgb.joblib`、`low.joblib`、`high.joblib`、`meta.json`；`meta.json` 的 `algorithm` 为 `PB_HGB`。
- 工作面参数（支架数、推进距离、历史表、OPC 源）来自中心配置库 `config/yyzj.db` 的 `faces` 表（页面新建/配置 OPC 维护）。
- 预测：服务通过 `algorithms/pb_hgb/plugin.py` 的 `make_predictor` 构造 `PbHgbPredictor`，支持下一刀、多步曲面（`predict_horizons`）和 `/predict` 的 `history` 入参。
- 参数：在“设置 → 通用参数 → PB_HGB”修改（EWMA 半衰期、HGB 超参、分位与共形常数）；改后需重新训练 PB_HGB 版本。
- 大屏：预测面板可勾选 `PB_HGB`（短名 `PB–HGB`，绿色曲线），曲面面板可单选切换；各算法 MAE 与「高亮最优」按训练留出集 MAE 统一判定。
