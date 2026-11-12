# 现场部署前 Mock 验收（以 40109 为例）

> 目的：在接入现场 OPC UA 之前，用本机 OPC UA mock + 真实历史逐刀表，把
> **采集 → 切刀识别 → 入库 → WebSocket/前端 → 预测 → 审核 → 训练数据** 整条链路跑一遍。
>
> 本文以 40109（172 台支架）为例。换其他工作面时，只需替换 `id`、`n_supports`、
> `step_m`、`history_xlsx`、`start_cut`、`base_distance_m` 和模型路径。
>
> 最近一次实测：2026-11-12，后端 `41 passed`，40109 mock 回放 422 刀，
> 触发候选刀 1 刀，预测、审核、训练数据链路均正常。

---

## 1. 适用范围与边界

适用：

- 新工作面第一次部署前；
- 现场 OPC UA 网络尚未接通，或不允许直接写现场库时；
- 修改了切刀识别内核、预测算法、数据源或前端后，需要回归验证时；
- 现场数据到位后，先用历史表做影子/回放验证时。

不适用：

- 不能用 mock 结果判断现场计刀精度；
- 不能用 mock 结果判断预测模型在现场的准确率；
- 不能把 mock profile 直接当现场 profile 使用。

原因：

- `replay` 把逐刀表每个快照当作一个判断周期，时间被压缩；
- mock 数据写入 `cuts.source = "mock"`，训练器会把它标记为合成数据；
- 40109 示例复用的是 ALZ 221 台切刀模型，不是 172 台专用模型。

---

## 2. 前置条件

1. 使用项目自带的 `.pixi\envs\default\python.exe`，不要用系统 Python。
2. 已准备好该工作面的标准逐刀表（列：相对刀数、推进距离/m、进刀时间、1#..N#）。
3. 该工作面的支架数、单刀推进距离已经确认。
4. 本机 `4890`（OPC mock）和 `8011`（大屏/API）端口未被占用。
5. 测试期间 `configs\faces\` 只放本次要测的 profile，避免其他工作面连不上
   OPC 时反复刷重连日志。

---

## 3. 准备测试 profile

复制示例：

```bat
copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
```

打开 `configs\faces\40109_mock.toml`，核对以下字段：

| 字段 | 40109 示例值 | 说明 |
| --- | --- | --- |
| `id` | `40109_mock` | URL/WS/目录名；不是支架数 |
| `n_supports` | `172` | 必须与历史表列数、OPC 点位数一致 |
| `step_m` | `0.865` | 单刀推进距离（米） |
| `history_xlsx` | `datas/40109总推进距离矿压数据.xlsx` | 历史逐刀表 |
| `algorithms` | `RF_LSTM, LightGBM, PB_HGB` | PINN 仅在提供匹配预训练包时启用 |
| `source.url` | `opc.tcp://127.0.0.1:4890` | mock 地址 |
| `source.index_start/end` | `1 / 172` | 范围长度必须等于 `n_supports` |
| `source.refresh_seconds` | `1` | mock 回放速度 |
| `source.time_step_seconds` | `300` | 每个快照前进 5 分钟 |
| `source.tag` | `mock` | 写入 `cuts.source` |
| `recognizer.model` | `models/activity/alz/pressure_activity_model.joblib` | 链路验证用；现场必须换 172 台模型 |
| `recognizer.start_cut` | `423` | 历史最后一刀 422，新候选刀从 423 开始 |
| `recognizer.base_distance_m` | `365.03` | 历史最后一刀距离 |
| `recognizer.maintenance_*` | `0 / 0` | mock 期间不暂停；现场必须恢复真实检修窗口 |

> **`start_cut` 和 `base_distance_m` 必须按该面实际数据计算：**
>
> - 全新 bootstrap：`start_cut = 历史最后一刀 + 1`；
> - `base_distance_m = 历史最后一刀的距离`；
> - 如果该面数据库里已经有新刀，则用 `max(cut_no) + 1` 和最后一刀距离，
>   否则会和已有刀号冲突。
>
> 历史最后一刀可以直接用 Excel 打开 `history_xlsx` 看最后一行：
> 第一列“相对刀数”+1 就是 `start_cut`，第二列“推进距离/m”就是
> `base_distance_m`。

> **重复测试前先清理：**
>
> ```bat
> reset.bat --face 40109_mock
> ```
>
> 否则数据库里已经有上一轮的候选刀、识别状态里也已经有事件，第二次回放会
> 接着编号或跳过时间，结果不可比。清理后需要重新执行第 5 节的 bootstrap。

---

## 4. 环境与配置自检

```bat
check.bat
```

应看到类似输出：

```text
√ 配置 config.toml：默认工作面 40109_mock ...
  · face=40109_mock ...：172 台支架，source=opcua，算法=RF_LSTM, LightGBM, PB_HGB
    √ 历史数据 ...\datas\40109总推进距离矿压数据.xlsx
    · 本地库 ...\var\faces\40109_mock\yyzj.db
√ 前端产物 web/dist 已就绪
```

如果历史数据是 `×`，先修正 `history_xlsx` 路径；如果本地库是 `·`，说明还没
bootstrap，下一步会创建。

---

## 5. 训练该面的初始预测模型

`bootstrap` 每次只训练一个算法。示例 profile 启用了三个算法，需要各跑一次：

```bat
bootstrap.bat --face 40109_mock --algorithm LightGBM
bootstrap.bat --face 40109_mock --algorithm PB_HGB
bootstrap.bat --face 40109_mock --algorithm RF_LSTM
```

第一次运行会先导入历史逐刀表，后续运行会跳过导入。

> 本次实测使用的是临时 profile `id=40109`；本文示例 profile 为 `id=40109_mock`。
> 两者使用同一份历史数据和同一套算法，训练结果应一致，只是工作区目录不同。

40109 实测参考输出：

```text
导入历史 422 刀（新增 422）
离线评估：前 337 刀训练，后 85 刀测试
LightGBM 测试集 MAE 3.184（沿用上一刀基线 3.738）
PB_HGB   测试集 MAE 3.320（沿用上一刀基线 3.864）
RF_LSTM  测试集 MAE 3.281（沿用上一刀基线 3.864）
模型 v0001 / v0002 / v0003 已上线
```

MAE 数值随数据和代码版本变化，只作为“训练确实跑通”的参考，不是验收阈值。

> 如果该面启用了 PINN，必须确认有匹配的预训练包；没有就把它从
> `algorithms` 中移除，不要为了跑通而临时打开。

---

## 6. 启动 OPC UA mock 回放

> **建议先启动第 7 节的 `serve`，再启动 `opcua_mock_server.bat`。** `serve` 连不上时会自动重连，
> 不会漏掉回放开头；如果先回放、几分钟后才开 `serve`，前面的历史快照会丢失，
> 可能导致预热不足或没有候选刀。

```bat
opcua_mock_server.bat --face 40109_mock --scenario replay
```

应看到：

```text
[mock] face=40109_mock endpoint=opc.tcp://127.0.0.1:4890 ns=2 supports=1..172 interval=1.0s replay=422 rows
[mock] 第 1 刀 0.865 m ...
...
[mock] 历史回放完成：422 刀
```

说明：

- `replay` 读取 profile 的 `history_xlsx`，按行写入 OPC UA 点位；
- 每行间隔由 `source.refresh_seconds` 控制，默认 1 秒；
- 采集时间每步前进 `time_step_seconds`，默认 5 分钟，用于满足 5 分钟判断周期；
- 422 刀全部回放约 7 分钟；
- mock 停止后 `serve` 会打印 OPC 重连失败，这是预期现象，停掉 `serve` 即可。

---

## 7. 启动服务

另开一个控制台：

```bat
serve.bat --port 8011
```

应看到：

```text
大屏 http://127.0.0.1:8011/  接口文档 http://127.0.0.1:8011/docs
```

浏览器打开 <http://127.0.0.1:8011/>，确认：

- 页面能正常加载；
- 顶栏工作面选择器显示 `40109 工作面（OPC mock 回放）`；
- 实时连接状态正常；
- 数据开始刷新。

### 7.1 多个工作面同时运行 / 按面切换

现场测试通常有两套：40109 + OPC mock，以及现场工作面 + 真实 OPC UA server。
`serve` 支持两种连接方式：

**方式 A：全部同时连接（默认 `opc_mode = "all"`）**

```bat
rem 40109 的 OPC mock
opcua_mock_server.bat --face 40109_mock --scenario replay

rem 现场真实 OPC UA server 已由现场系统启动
serve.bat
```

`serve` 会为 `configs/faces/` 下的每个 profile 各启动一个 OPC 采集任务；
每个面独立重连，互不影响。适合 mock 和真实 server 都在线时做对比测试。

**方式 B：只连接当前面（`opc_mode = "active"`）**

```bat
serve.bat --opc-mode active
```

启动时只连接 `default_face`。前端切换工作面时会调用：

```text
POST /api/v1/faces/activate?face=<id>
```

服务端停止旧面的 OPC 采集任务，再启动新面的采集任务。适合现场只允许一个
OPC 连接，或只想启动一套 mock/真实 server 的情况。

注意：

- `serve` 不会自动启动 `opcua_mock_server.bat`。切到某个 mock 面前，先运行对应的
  `opcua_mock_server.bat --face <id>`。
- 切到真实现场面前，现场 OPC UA server 必须已经在线。
- `active` 是全局模式：多个大屏同时切换不同工作面时，以最后一次切换为准。
- 如果希望 mock 和真实 server 同时在线、切换只影响前端显示，不要用
  `active`，保持默认 `all`。

---

## 8. 验收检查

### 8.1 工作面与状态接口

```powershell
Invoke-RestMethod 'http://127.0.0.1:8011/api/v1/faces' | ConvertTo-Json -Depth 5
Invoke-RestMethod 'http://127.0.0.1:8011/api/v1/status?face=40109_mock' | ConvertTo-Json -Depth 5
```

确认：

- `/faces` 返回 `id=40109_mock`、`n_supports=172`；
- `/status` 的 `face_id=40109_mock`；
- `latest_cut` 随着回放从 422 开始增长；
- `algorithms` 中三个算法都有 active 版本。

### 8.2 新候选刀

```powershell
Invoke-RestMethod 'http://127.0.0.1:8011/api/v1/cuts/latest?face=40109_mock' | ConvertTo-Json -Depth 5
```

40109 实测在回放早期触发第 423 刀：

| 字段 | 实测值 |
| --- | --- |
| `cut_no` | `423` |
| `distance_m` | `365.895` |
| `source` | `mock` |
| 活动评分 | `0.63491`（模型阈值 0.6） |
| 支架读数长度 | `172` |

新候选刀不一定每次都会出现，取决于历史数据形态和模型。**没有候选刀时，
不要直接调低 threshold 或改判定规则**，先检查模型、支架数、检修窗口和数据质量。

### 8.3 WebSocket 实时消息

浏览器开发者工具 → Network → WS → `/ws/realtime?face=40109_mock`，或看大屏面板。

应能看到以下消息类型中的多种：

```text
snapshot
reading
evaluation
alert
review_pending
prediction
review_updated
```

40109 实测收到：

- `snapshot`：`face=40109_mock`、`n_supports=172`；
- `reading`：第 423 刀 172 个支架读数；
- `evaluation`：预测评分；
- `alert`：数据检查、危险压力、审核升级；
- `review_pending`：待处理数量变化；
- `prediction`：第 424 刀预测。

### 8.4 曲面与预测接口

```powershell
Invoke-RestMethod 'http://127.0.0.1:8011/api/v1/surface?face=40109_mock&limit=30' | ConvertTo-Json -Depth 3
```

确认：

- `n_supports=172`；
- `items` 最后一项是新增候选刀；
- `forecast.items` 至少有 1 个 horizon；
- 预测值长度等于 172。

### 8.5 审核与训练数据

查看待处理：

```powershell
Invoke-RestMethod 'http://127.0.0.1:8011/api/v1/review/cuts?face=40109_mock&status=pending' | ConvertTo-Json -Depth 4
```

40109 实测第 423 刀因“预测与实际不符”进入待处理。确认后：

```powershell
$body = '{}'
Invoke-RestMethod -Method Post `
  -Uri 'http://127.0.0.1:8011/api/v1/review/cuts/423/approve?face=40109_mock' `
  -Body $body -ContentType 'application/json' | ConvertTo-Json -Depth 4
```

确认：

- 返回 `status=approved`；
- `/review/cuts?status=pending` 中不再包含该刀；
- 该刀进入训练数据池。

可选：直接查库确认（把路径换成实际工作区）：

```powershell
.pixi\envs\default\python.exe -c "import sqlite3; c=sqlite3.connect(r'var/faces/40109_mock/yyzj.db'); print(c.execute('select cut_no,distance_m,source,status from cuts where cut_no>422').fetchall())"
```

### 8.6 训练器是否看到新数据

```bat
trainer.bat once --face 40109_mock --mode finetune --algorithm RF_LSTM
```

如果只新增了 1 刀，输出类似：

```text
跳过本轮：验证窗口（第 394–423 刀）未完全落在当前版本训练截止（第 422 刀）之后，等待新数据
```

这是**正常保护**，不是失败：增量训练要求验证窗口整体位于当前模型训练截止之后。
只有累计足够的新确认刀数（默认 30 刀）后才会真正增量训练。

验收目标是确认：

- 训练器能读到该面；
- 新增已确认刀数能被统计；
- 训练器不会用不足的验证数据强行训练。

---

## 9. 本次 40109 实测结果（参考）

> 下表是本次实测记录。实测临时 profile 的 `id=40109`；本文示例 profile 的
> `id=40109_mock`，数据与算法相同，工作区目录不同。

| 检查项 | 结果 |
| --- | --- |
| 工作面 | `40109`，172 台支架 |
| 历史数据 | 422 刀，最后一刀距离 365.03 m |
| 初始模型 | LightGBM `v0001`、PB_HGB `v0002`、RF_LSTM `v0003` |
| 初始 MAE | 3.184 / 3.320 / 3.281 |
| OPC 回放 | 422 刀全部写入，约 7 分钟 |
| 候选刀 | 第 423 刀，评分 0.63491，距离 365.895 m |
| 预测 | 423 刀三算法 MAE 3.150 / 3.260 / 3.162，基线 4.080 |
| 下一刀预测 | 424 刀已写入数据库 |
| WebSocket | reading / evaluation / alert / review_pending / prediction 均收到 |
| 前端 | `/` 200，surface 包含 423 刀和 30 刀预测 |
| 训练数据 | 422 刀后新增已确认 1 刀；finetune 正确等待 30 刀验证窗口 |
| 自动化测试 | `41 passed` |

---

## 10. 验收通过标准

以下全部满足才算 mock 验收通过：

- [ ] `check.bat` 能识别该工作面，`n_supports` 与历史表列数一致；
- [ ] bootstrap 能为所有启用算法创建 active 版本；
- [ ] `opcua_mock_server.bat --scenario replay` 能把历史表全部回放完成，无异常中断；
- [ ] `serve` 启动后 `/api/v1/faces` 和 `/api/v1/status` 正常；
- [ ] 至少触发 1 条候选刀，且读数长度等于 `n_supports`；
- [ ] 新候选刀写入数据库，`source` 与 profile 的 `tag` 一致；
- [ ] 启用算法都写出了新刀的预测，且没有异常堆栈；
- [ ] WebSocket 收到 `reading` / `prediction` 等实时消息；
- [ ] 前端能加载，工作面选择器正确，曲面包含新刀；
- [ ] 审核接口能把新刀从待处理改为已确认；
- [ ] 训练器能统计新增已确认刀数，不会用不足的数据强行训练；
- [ ] `serve.log` / `trainer.log` 中没有未解释的 ERROR/Traceback。

---

## 11. 常见问题

### 11.1 启动 serve 时一直 ConnectionRefused

正常。先启动 `opcua_mock_server.bat`，或确认 mock 的端口与 `source.url` 一致。

### 11.2 回放完了但没有候选刀

按顺序检查：

1. `recognizer.model` 是否存在；
2. 是否使用了该面专用切刀模型（40109 当前复用 221 台模型，只能做结构验证）；
3. `maintenance_start_hour/end_hour` 是否把回放时间全部挡住了；
4. `time_step_seconds` 是否让采集时间落在 5 分钟判断周期上；
5. 历史表是否大量空值，导致有效支架比例低于 `valid_ratio_min`；
6. 日志中是否有 `支架数 ... 与配置 ... 不一致，跳过`。

**不要**为了出刀直接把 `threshold` 调成负数或关闭数据质量检查。那只能验证代码
能走通，不能验证识别逻辑。

### 11.3 提示 state 文件支架数量/推进距离/判断周期不同

说明复用了旧工作面的识别状态文件。给新工作面使用新的 `recognizer.state` 路径，
或删除旧 state 后重新回放。

### 11.4 候选刀号与数据库已有刀号冲突

调整：

- `recognizer.start_cut = 当前数据库最大刀号 + 1`；
- `recognizer.base_distance_m = 当前数据库最大刀号对应的推进距离`。

### 11.5 端口被占用

同时修改 profile 的 `source.url` 和启动命令的 `--port`，例如：

```toml
url = "opc.tcp://127.0.0.1:4891"
```

```bat
opcua_mock_server.bat --face 40109_mock --scenario replay --port 4891
serve.bat --port 8012
```

### 11.6 日志太多

默认 INFO 已经屏蔽 `asyncua` 的逐批读取日志。需要排查时再设置：

```bat
set YYZJ_LOG_LEVEL=DEBUG
```

---

## 12. 清理测试数据

测试完成后：

```bat
reset.bat --face 40109_mock
```

会删除 `var\faces\40109_mock\`（该面的数据库、模型、识别状态）。
不会影响其他工作面；全局 `var\logs\` 不受影响，需要时手工清理。

如果不再需要测试 profile：

```bat
del configs\faces\40109_mock.toml
```

---

## 13. 切换到现场 profile

mock 验收通过后，不要直接改 mock profile 上线。新建现场 profile，至少修改：

| 项目 | mock 值 | 现场值 |
| --- | --- | --- |
| `id` | `40109_mock` | 现场工作面 id，如 `40109` |
| `source.type` | `opcua` | 只能是 `opcua`；SQL/xlsx 源已移除 |
| `source.url` | `opc.tcp://127.0.0.1:4890` | 现场 OPC UA 地址 |
| `source.namespace_index` | `2` | 现场命名空间索引 |
| `source.node_id_template` | mock 模板 | 现场 NodeId 模板 |
| `source.refresh_seconds` | `1` | 现场刷新周期，通常 `60` |
| `source.time_step_seconds` | `300` | **删除**，使用真实时间 |
| `source.tag` | `mock` | `opcua` |
| `recognizer.model` | ALZ 221 台模型 | 该面专用切刀模型 |
| `recognizer.start_cut` | `423` | 现场实际起始刀号 |
| `recognizer.base_distance_m` | `365.03` | 现场实际起始距离 |
| `recognizer.maintenance_*` | `0 / 0` | 现场真实检修窗口 |
| `algorithms` | 三个预测算法 | 现场实际启用的算法 |

现场 profile 准备好后：

1. 再执行一次 `check.bat`；
2. 用现场历史表执行 bootstrap；
3. 接入现场 OPC UA，观察 `/status`、WebSocket、数据库是否持续更新；
4. 现场数据到位后，先做回放/影子验证，再决定是否重训切刀模型；
5. 不要用 mock 的候选刀数量或预测 MAE 作为现场验收指标。
