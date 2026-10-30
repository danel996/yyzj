"""pb_hgb 算法包：物理基线+HGB修正模型（实验一 5 分钟头 + 实验二 前方压力水平）。

独立代码，不参与 40109 系统运行。

模块：
    zhijia_5min       5 分钟压力预测、80% 预测区间、移架预警（原样保留公开函数签名）
    zhijia_forecast   前方压力水平、下一刀压力、Excel 读取（load_excel）

预训练权重在 models/ 下（*.joblib 未纳入 git）；参数文件 params_5min.json 提供
Burgers 系数与特征名。算法说明见同目录 README.md。
"""
