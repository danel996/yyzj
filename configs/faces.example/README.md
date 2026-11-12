# 工作面 profile 使用说明

1. 按本次要用的工作面复制示例到 `configs/faces/`，**不要一次全放**，否则未接通的
   现场面会反复刷 OPC 重连日志：

   ```bat
   rem 现场 221 台工作面
   copy configs\faces.example\alz.toml configs\faces\alz.toml

   rem 本地 OPC UA mock 演示
   copy configs\faces.example\alz_mock.toml configs\faces\alz_mock.toml

   rem 40109 历史 172 台回放
   copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
   ```

2. 修改现场参数：`id`、`name`、`n_supports`、`step_m`、`history_xlsx`、`[source]`、`[recognizer]`。
   `source.type` 只支持 `opcua`（现场地址或 OPC mock 地址）；`history_xlsx` 只用于
   bootstrap/replay，不是实时数据源。
3. 新增工作面 = 新增 `configs/faces/<新id>.toml`，不需要改代码或 `config.toml`。
4. 指定 profile 目录：

   ```bat
   python run.py serve --faces-dir D:\yyzj-config\faces
   ```

   或设置环境变量 `YYZJ_FACES_DIR`。

5. 本地 mock 演示：

   ```bat
   opcua_mock_server.bat --face alz_mock
   serve.bat
   ```

   注意：`alz_mock` 与 `alz` 使用不同 id，数据互不影响。

   多个工作面同时在线时用默认 `opc_mode = "all"`；如果只想连接当前工作面、
   切换时自动停止旧连接，使用：

   ```bat
   serve.bat --opc-mode active
   ```

6. 用真实历史表回放（40109 172 台示例）：

   ```bat
   rem bootstrap 每次训练一个算法；示例 profile 启用了三个，需要各跑一次
   bootstrap.bat --face 40109_mock --algorithm LightGBM
   bootstrap.bat --face 40109_mock --algorithm PB_HGB
   bootstrap.bat --face 40109_mock --algorithm RF_LSTM
   opcua_mock_server.bat --face 40109_mock --scenario replay
   serve.bat
   ```

   `replay` 把 `history_xlsx` 的每一刀快照按 `time_step_seconds` 推进，
   用于验证 OPC → 识别 → 入库/推送链路；时间被压缩，不能用于评估真实
   进刀时刻或模型精度。完整验收步骤见
   [`docs/现场部署前Mock验收.md`](../../docs/现场部署前Mock验收.md)。

7. 现场数据未到位前，切刀识别模型只能做回放/合成验证；不要为了“有输出”而调低阈值或改判定规则。
   40109 示例当前复用 ALZ 221 台切刀模型，现场必须换成 172 台专用模型。
