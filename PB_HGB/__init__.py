"""PB_HGB 算法包：物理基线+HGB修正模型（实验一 5 分钟头 + 实验二 前方压力水平）。

已接入 40109 平台：`plugin.py` / `predictor.py` / `bundle.py` 提供统一算法接口，
平台版本包为 hgb.joblib / low.joblib / high.joblib / meta.json。

模块：
    features          平台训练/推理共用：EWMA 物理基线 + HGB 修正特征
    models            残差 HGB 点回归 + 分位回归 + 共形校准
    plugin/predictor  平台统一算法接口与推理适配器
    zhijia_5min       5 分钟压力预测、80% 预测区间、移架预警（原样保留公开函数签名）
    zhijia_forecast   前方压力水平、下一刀压力、Excel 读取（load_excel）

预训练权重在 models/ 下（*.joblib 未纳入 git）；参数文件 params_5min.json 提供
Burgers 系数与特征名。算法说明见同目录 README.md。
"""
