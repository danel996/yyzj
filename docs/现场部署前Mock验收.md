# 现场部署前 Mock 验收（速查）

> 目标：用 OPC UA mock 回放真实历史逐刀表，验证
> `OPC UA → 切刀识别 → 入库/WebSocket → 预测 → 审核 → 训练数据` 整条链路。
>
> 本文只保留操作步骤和检查项。profile 字段、参数含义、mock 边界等技术细节见
> `README.md` 的 **1.12 / 1.13 节**。

## 1. 边界

- 只验证链路，不能判断现场计刀精度或预测准确率。
- `replay` 会压缩时间，候选刀时间不是真实历史时间。
- mock 数据写入 `cuts.source = "mock"`，训练器按合成数据标记。
- 40109 示例复用 ALZ 221 台切刀模型，不能据此判断 172 台精度。

## 2. 准备

```bat
copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
check.bat
```

检查：

- `n_supports=172`，历史表列数、OPC 点位数一致；
- `source.type="opcua"`，mock 地址 `opc.tcp://127.0.0.1:4890`；
- `source.tag="mock"`；
- `recognizer.start_cut=423`，`base_distance_m=365.03`；
- `maintenance_start_hour/end_hour=0/0`；
- 40109 示例的切刀模型是 221 台模型，只用于链路验证。

> `start_cut` 规则：历史最后一刀 + 1；若库里已有新刀，用 `max(cut_no) + 1`。
> `base_distance_m` 取最后一刀的推进距离。重复测试前先
> `reset.bat --face 40109_mock`，再重新 bootstrap。

## 3. 启动

先训练该面的预测模型（每个算法一次）：

```bat
bootstrap.bat --face 40109_mock --algorithm LightGBM
bootstrap.bat --face 40109_mock --algorithm PB_HGB
bootstrap.bat --face 40109_mock --algorithm RF_LSTM
```

先启动服务：

```bat
serve.bat --port 8011
```

再启动 mock 回放：

```bat
opcua_mock_server.bat --face 40109_mock --scenario replay
```

预期：

```text
[mock] face=40109_mock endpoint=opc.tcp://127.0.0.1:4890 ... replay=422 rows
[mock] 历史回放完成：422 刀
```

422 刀约 7 分钟；每行 1 秒，采集时间每步前进 5 分钟。

## 4. 验收清单

| 项目 | 操作 | 通过标准 |
| --- | --- | --- |
| 工作面 | `GET /api/v1/faces` | 有 `40109_mock`，`n_supports=172` |
| 状态 | `GET /api/v1/status?face=40109_mock` | `face_id` 正确，算法有 active 版本 |
| 候选刀 | `GET /api/v1/cuts/latest?face=40109_mock` | 出现新刀，`values` 长度 172，`source=mock` |
| WebSocket | 浏览器 Network → WS | 收到 `snapshot/reading/prediction/evaluation` 等 |
| 曲面 | `GET /api/v1/surface?face=40109_mock&limit=30` | 包含新刀，`forecast.items` 非空 |
| 审核 | `POST /api/v1/review/cuts/<cut>/approve?face=40109_mock` | 返回 `approved`，待处理数减少 |
| 训练数据 | `trainer.bat once --face 40109_mock --mode finetune --algorithm RF_LSTM` | 能统计新增已确认刀；不足验证窗口时等待 |
| 日志 | `var/logs/serve.log` | 没有未解释的 ERROR/Traceback |

40109 实测参考：回放早期触发第 423 刀，评分 0.63491，三算法预测均写入。
没有候选刀时先查模型、`start_cut`、检修窗口、`time_step_seconds`、有效支架比例，
**不要调低 threshold**。

## 5. 多工作面

- 默认 `opc_mode="all"`：`serve` 同时连接所有 profile；mock 和真实 server 都保持在线。
- 只连当前面：`serve.bat --opc-mode active`；前端切面时自动停旧连新。
- `serve` 不会自动启动 mock；切到某个 mock 面前先运行对应的
  `opcua_mock_server.bat --face <id>`。

详细说明见 `README.md` 1.12 节。

## 6. 常见问题

- **serve 一直 ConnectionRefused**：mock 未启动或端口不一致，属正常重连。
- **走完没有候选刀**：查模型、支架数、检修窗口、`time_step_seconds`、有效支架比例；
  不要通过调低阈值“造”候选刀。
- **state 文件不匹配**：换新的 `recognizer.state` 或删除旧 state 后重放。
- **刀号冲突**：把 `start_cut`/`base_distance_m` 改成数据库最大值之后。
- **finetune 跳过**：只新增 1 刀时验证窗口不足，属正常保护。
- **端口冲突**：同时改 profile 的 `source.url` 和启动命令的 `--port`。

## 7. 清理

```bat
reset.bat --face 40109_mock
del configs\faces\40109_mock.toml
```

## 8. 切换现场 profile

不要直接改 mock profile 上线。新建现场 profile，至少修改：

- `id` 改为现场面 id；
- `source.url` 改为现场 OPC UA 地址；
- `source.refresh_seconds` 改为现场周期（通常 60）；
- `source.time_step_seconds` 删除或设为 0；
- `source.tag` 改为 `opcua`；
- `recognizer.model` 换成该面专用切刀模型；
- `recognizer.start_cut`/`base_distance_m` 按现场数据设置；
- `maintenance_*` 恢复真实检修窗口；
- 用现场历史表重新 bootstrap。

现场数据到位后先做回放/影子验证，再决定是否重训切刀模型；不要用 mock 的候选刀数量
或预测 MAE 作为现场验收指标。
