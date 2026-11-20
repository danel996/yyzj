# RF_LSTM（随机森林–长短期记忆网络堆叠集成回归模型）

## 独立开发环境

在本目录下任选一种方式；`PYTHONPATH=..` 让算法包能引用仓库根的 `yyzj` 配置/存储工具。

```bat
REM pixi（推荐，依赖版本与主项目一致）
pixi install
pixi run

REM 或 venv
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
set PYTHONPATH=..
python main.py
```

`main.py` 是独立脚本：默认统一读取 `../../datas/40109总推进距离矿压数据集.xlsx`；
`python main.py --fast` 小轮数快速跑通，`python main.py --demo` 只用合成数据检查特征链路。

> 平台运行时不依赖这份固定文件：`serve`/`trainer` 按工作面 profile 的 `history_xlsx`
> 导入历史，再从该面数据库训练和推理；独立脚本的 40109 路径只作示例。

## 目录

| 文件 | 作用 |
|---|---|
| `main.py` | 独立开发/训练/评估脚本（`if __name__ == "__main__"`） |
| `features.py` | 特征工程（训练/推理共用） |
| `models.py` | RF + LSTM + 线性融合 |
| `bundle.py` | 版本包读写 |
| `predictor.py` | 平台推理适配器 |
| `plugin.py` | 统一算法接口（平台只依赖这个文件） |
| `horizon_eval.py` | 多步误差评估（研究用） |

新增/修改算法内部实现后，平台侧只需保证 `plugin.py` 的接口签名不变。
