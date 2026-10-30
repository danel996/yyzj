"""rf_lstm 算法包：随机森林–长短期记忆网络堆叠集成回归模型。

模块：
    features      特征工程（训练与推理共用，只使用第 t 刀及之前的数据）
    models        RF + LSTM + 线性融合，训练/微调/推理
    bundle        版本包读写：var/models/vNNNN/{rf.joblib, lstm.keras, meta.json, cdf.png}
    horizon_eval  多步预测误差增长离线评估（研究用）

平台侧（`yyzj/core/algorithms.py`）通过 `RfLstmPredictor` 适配到统一的「预测下一刀」协议；
版本包的可用性判断与清理在 `yyzj/core/bundle.py`（跨算法通用）。
"""
