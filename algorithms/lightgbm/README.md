# LightGBM（轻量级梯度提升树）

原研究脚本 `main.py` 读取长表并训练点回归/分位模型；平台侧通过 `adapter.py` 将本地库 `cuts`
转成同样的长表特征，`plugin.py` 提供统一算法接口。

## 独立开发环境

```bat
REM pixi（推荐）
pixi install
pixi run

REM 或 venv
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
set PYTHONPATH=..
python main.py
```

`main.py` 是独立脚本，入口为 `if __name__ == "__main__"`；默认读取
`../../datas/40109总推进距离矿压数据集.xlsx`，与 RF_LSTM/PINN 使用同一份数据。

> 平台运行时按工作面 profile 的 `history_xlsx` 和该面数据库训练；固定 40109 路径只用于
> 独立脚本示例。多工作面下每个面有自己的模型版本目录。

## 目录

| 文件 | 作用 |
|---|---|
| `main.py` | 独立研究脚本（长表 → 61 维特征 → LightGBM 点/分位模型） |
| `adapter.py` | 平台适配：cuts→长表、训练/评估、下一刀/多步推理 |
| `bundle.py` | 版本包读写：point/low/high.joblib + meta.json |
| `predictor.py` | 平台推理适配器 |
| `plugin.py` | 统一算法接口（平台只依赖这个文件） |
