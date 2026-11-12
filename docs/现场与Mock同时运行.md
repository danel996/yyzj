# 现场与 Mock 同时运行

> 只列操作步骤。`all` / `active` 模式说明和边界见 `README.md` 的 1.12 / 1.14 节。

## 1. 准备两个 profile

```bat
copy configs\faces.example\alz.toml configs\faces\<field>.toml
copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
check.bat
```

确认：

- 现场 profile 的 `source.url` 指向现场 OPC UA；
- mock profile 的 `source.url` 指向 `opc.tcp://127.0.0.1:4890`；
- 两个 profile 的 `id` 不同；
- 测试期间 `configs\faces\` 只放这两个 profile。

## 2. 训练两个面

```bat
bootstrap.bat --face <field> --algorithm LightGBM
bootstrap.bat --face <field> --algorithm PB_HGB
bootstrap.bat --face <field> --algorithm RF_LSTM

bootstrap.bat --face 40109_mock --algorithm LightGBM
bootstrap.bat --face 40109_mock --algorithm PB_HGB
bootstrap.bat --face 40109_mock --algorithm RF_LSTM
```

## 3. 方式 A：同时连接（默认 `all`）

1. 确认现场 OPC UA server 已在线；
2. 启动 mock：

```bat
opcua_mock_server.bat --face 40109_mock --scenario replay
```

3. 启动服务：

```bat
serve.bat
```

4. 另开控制台启动训练器：

```bat
trainer.bat
```

此时 `serve` 同时连接现场和 40109 mock，前端切换只影响显示。

## 4. 方式 B：按面切换（`active`）

```bat
serve.bat --opc-mode active
```

只连接 `default_face`。默认面由 `config.toml [app].default_face` 决定；
为空时按 profile 文件名排序取第一个。

启动默认面对应的数据源：

- 默认面是 `40109_mock`：先启动 `opcua_mock_server.bat --face 40109_mock --scenario replay`；
- 默认面是现场：确认现场 OPC UA server 在线。

前端切换工作面时，服务端自动停旧连新，等价于：

```powershell
Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8000/api/v1/faces/activate?face=<id>'
```

切到 mock 面前，先启动对应的 `opcua_mock_server.bat`；
切到现场面前，确认现场 OPC UA server 在线。

## 5. 验证

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/faces' | ConvertTo-Json -Depth 4
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/status?face=<field>' | ConvertTo-Json -Depth 4
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/status?face=40109_mock' | ConvertTo-Json -Depth 4
```

确认：

- `/faces` 同时有现场和 `40109_mock`；
- 两个面的 `n_supports` 正确；
- 浏览器切换到每个面都有实时读数/预测；
- `var\logs\serve.log` 中没有未解释的 ERROR/Traceback。

## 6. 停止

- `serve` / `trainer`：各自控制台按 `Ctrl+C`；
- mock：回放结束后自动退出，或按 `Ctrl+C`；
- 现场 OPC UA server 由现场系统管理。

## 7. 注意

- `all` 模式下未启动的 OPC server 会持续重连并记录错误日志；
- `active` 是全局模式，多个大屏同时切换不同面时以最后一次为准；
- `serve` 不会自动启动 mock；
- 测试结束可用 `reset.bat --face 40109_mock` 清理 mock 数据。
