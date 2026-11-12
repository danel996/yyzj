# Mock 运行（现场部署前验收）

> 只列 mock 验收操作步骤。mock 边界、profile 字段和故障解释见 `README.md`
> 的 1.12 / 1.13 节。现场真实接入见 `docs/现场运行.md`。

## 1. 准备

```bat
copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
check.bat
```

确认：

- `n_supports` 与历史表列数一致；
- `source.type="opcua"`，地址 `opc.tcp://127.0.0.1:4890`；
- `source.tag="mock"`；
- `recognizer.start_cut=423`，`base_distance_m=365.03`；
- `maintenance_start_hour/end_hour=0/0`。

重复测试前：

```bat
reset.bat --face 40109_mock
```

## 2. 训练初始模型

```bat
bootstrap.bat --face 40109_mock --algorithm LightGBM
bootstrap.bat --face 40109_mock --algorithm PB_HGB
bootstrap.bat --face 40109_mock --algorithm RF_LSTM
```

## 3. 启动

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

## 4. 验收

| 项目 | 操作 | 通过标准 |
| --- | --- | --- |
| 工作面 | `GET /api/v1/faces` | 有 `40109_mock`，`n_supports=172` |
| 状态 | `GET /api/v1/status?face=40109_mock` | `face_id` 正确，算法有 active 版本 |
| 候选刀 | `GET /api/v1/cuts/latest?face=40109_mock` | `values` 长度 172，`source=mock` |
| WebSocket | 浏览器 Network → WS | 收到 `snapshot/reading/prediction/evaluation` |
| 曲面 | `GET /api/v1/surface?face=40109_mock&limit=30` | 包含新刀，`forecast.items` 非空 |
| 审核 | `POST /api/v1/review/cuts/<cut>/approve?face=40109_mock` | 返回 `approved`，待处理数减少 |
| 训练数据 | `trainer.bat once --face 40109_mock --mode finetune --algorithm RF_LSTM` | 能统计新增已确认刀 |
| 日志 | `var\logs\serve.log` | 无未解释的 ERROR/Traceback |

40109 实测回放早期触发第 423 刀，评分 `0.63491`。

## 5. 清理

```bat
reset.bat --face 40109_mock
del configs\faces\40109_mock.toml
```

## 6. 常见问题

- **serve 连接失败**：mock 未启动或端口不一致；先启动 mock。
- **没有候选刀**：查模型、`start_cut`、检修窗口、`time_step_seconds`、有效支架比例；
  不要调低 threshold。
- **state 不匹配**：换新的 `recognizer.state` 或删除旧 state。
- **刀号冲突**：把 `start_cut`/`base_distance_m` 改成数据库最大值之后。
- **finetune 跳过**：只新增 1 刀时验证窗口不足，属正常保护。
- **端口冲突**：同时改 profile 的 `source.url` 和启动命令的 `--port`。
