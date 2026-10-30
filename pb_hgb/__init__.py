"""pb_hgb 算法包：物理基线+HGB修正模型（实验一 5 分钟头 + 实验二 前方压力水平）。

模块：
    zhijia_5min       5 分钟压力预测、80% 预测区间、移架预警（原样保留公开函数签名）
    zhijia_forecast   前方压力水平、下一刀压力、Excel 读取（load_excel）

接入 40109 系统时由 `yyzj.core.pb_hgb_model` 调用：
    - 训练用 `zhijia_5min._state/_features` 的特征顺序，目标切到「下一刀刀内最大压力」；
    - 推理用 `predict_next_cut`（见 yyzj/core/pb_hgb_model.py）。
预训练权重在 models/ 下（未纳入 git）。它只用于读取 Burgers 系数与特征名，
且是 5 分钟尺度，**不参与运行时兜底**；面板的「下一刀」必须先在目标环境训练版本。
"""
