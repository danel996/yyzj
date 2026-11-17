# OPC 现场契约对齐（以 demo 为准）设计

| 项 | 内容 |
| --- | --- |
| 日期 | 2026-11-15 |
| 状态 | 已确认（2026-11-15：只建 2 个契约点位，不提供 `--full-tree`） |
| 适用范围 | `yyzj/ingest/opcua/client.py`、`yyzj/ingest/mock_opcua.py`、`yyzj/server/app.py`、`web/src/views/faces/*`、测试与运行文档 |

## 1. 背景与目标

现场 OPC UA 服务端以 `alz-opc-ua/03-opcua-client-demo.py` 和 `alz-opc-ua/config.toml` 为准。demo 已在现场核对过：

- 端点 `opc.tcp://192.168.54.22:60020`
- 命名空间 `ns=2`
- String NodeId：`ns=2;s=shields/{index}/sensor/{left|right}_pressure1`
- 支架 1~221，步长 1
- 只采集 2 路压力：左前立柱压力、右前立柱压力
- 数据类型 String，如 `"33.3"`
- 刷新周期 60 秒
- 默认 poll 批量 Read，批量大小 200
- 无安全策略、匿名
- 浏览路径 `Alz液压支架/{index}/传感器/{point}`

目标：

1. 主项目按 demo 的现场参数开箱可用，减少首次部署手工改 172→221、改 URL、改步长。
2. OPC mock 作为 40109 的等价服务端：同样的 NodeId、命名空间、树结构、2 个独立压力点、172 架、String 类型。
3. 现场调试能直接用 demo 的 `check` / `read` / `collect` / `discover` 验证 mock，也能用页面“测试连接”看到首/中/尾支架、命名空间和数据类型。
4. 不破坏现有 40109（172 架）mock 面。

## 2. 非目标

- 不把主项目运行时改成 browse 模式；现场读取仍用 string NodeId。
- 不把主项目采集点位从 2 个扩到图片中的 24 个；demo 的采集契约就是 2 个。
- 不改训练算法、预测算法、数据库结构。
- 不实现 OPC 用户名/证书的新能力；现有能力保留。
- 不把 mock 的其余 22 个点位建出来；mock 只暴露 demo 的 2 个契约点位。

## 3. 方案对比

### 方案 A：只修 mock 数据

只修左右压力同值、mock 主项目默认值。

- 优点：改动最小。
- 缺点：`discover` 仍然找不到 `Alz液压支架/传感器`，现场排障仍要另开 demo；页面测试仍只看第一个支架。

### 方案 B：mock 契约 + 主项目预设 + 诊断（推荐）

- mock 增加根/分组/中文 BrowseName/ns=2，保留 2 个契约点位；
- mock 左右压力独立生成；
- 新建工作面增加“ALZ 现场（221 架）/ 40109 回放（172 架）”预设；
- `/opc/test` 抽查首/中/尾支架，返回 namespace、数据类型、源时间；
- 补测试和文档。

### 方案 C：完整复刻图片 24 点位 + browse/订阅运行时

- 在 B 的基础上把 22 个非契约点位也建出来，并给主项目加 browse 模式、订阅采集。
- 优点：UaExpert 观感最接近图片。
- 缺点：22 个点位的真实 `point_id` 未知；browse/订阅会扩大运行时改造面，demo 默认并不使用。

**采用方案 B。** 方案 C 不实施，mock 只保留 2 个契约点位。

## 4. 详细设计

### 4.1 mock 地址空间

`yyzj/ingest/mock_opcua.py` 的 `serve()` 改为：

```text
Objects
└─ Alz液压支架                 ns=2, BrowseName=Alz液压支架
   └─ 1                        ns=2, NodeId=ns=2;s=shields/1
      └─ 传感器                ns=2, NodeId=ns=2;s=shields/1/sensor
         ├─ 左前立柱压力        ns=2;s=shields/1/sensor/left_pressure1
         └─ 右前立柱压力        ns=2;s=shields/1/sensor/right_pressure1
```

- 所有 BrowseName 使用 `ua.QualifiedName(name, ns)`，不再用裸字符串（避免 ns=0）。
- 变量 DisplayName 设为 `Alz液压支架/{index}/传感器/{point}`，与 UaExpert 截图的 Data Access View 对齐。
- 变量保持 `VariantType.String`、只读 AccessLevel。
- 只建 2 个契约点位：左前立柱压力、右前立柱压力。
- 服务端名称固定 `yyzj-mock-40109`。

### 4.2 mock 数据集

- 只保留 `HistoryReplay`，固定回放 40109 历史宽表：
  - 左前沿用历史宽表值；
  - 右前用确定性的小幅偏移生成，例如 `left - 1.1 + 0.6 * sin(i / 3)`；
  - 左前为无效值时，右前同样写 `"-1"`。
- `serve()` 按点位分别写值，不再让两个点共用 `values[i]`。
- 固定 1 秒/刀，仅用于本地测试加速。

### 4.3 mock 启动参数

| 参数 | 默认 | 作用 |
| --- | --- | --- |
| `--port PORT` | `4890` | 监听端口 |
| `--host HOST` | `127.0.0.1` | 监听/宣告地址；其他机器连接时用 `0.0.0.0` |

约束：

- 数据、支架范围、点位、namespace、类型和地址空间全部固定为 40109；
- 不提供 `--interval`、`--count`、`--face`、`--server-name`；
- 固定 1 秒/刀，约 7 分钟回放完。

mock 格式验证命令（40109，172 架）：

```bat
opcua_mock_server.bat
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 --start 1 --end 172 check
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 --start 1 --end 3 read --no-csv
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 discover
```

### 4.4 主项目新建工作面预设

在 `web/src/views/faces/faceDefaults.ts` 增加：

```ts
ALZ 现场（221 架）:
  n_supports=221, step_m=1.0, tag=opcua,
  url=opc.tcp://192.168.54.22:60020, refresh_seconds=60

40109 回放（172 架）:
  n_supports=172, step_m=0.865, tag=mock,
  url=opc.tcp://127.0.0.1:4890, refresh_seconds=1
```

- `FaceCreateDialog` 增加“使用场景”选择，切换时带出支架数、步长、数据源地址和 tag。
- 默认选中 `ALZ 现场`，因为现场契约以 demo 为准；40109 仍是一键可切换的预设。
- `blankFacePayload()` 用预设生成 `source.index_end`、`advance_per_cut_m`，避免新建 221 架后 OPC 范围仍是 172。
- 已有工作面不受影响；`SourceCfg` 的代码默认值仍保留 172，避免影响旧配置和测试。

### 4.5 `/opc/test` 现场诊断

把当前“只读第一个支架”扩展为：

1. 连接一次，读取 namespace array；
2. 抽查 `index_start`、`(index_start+index_end)//2`、`index_end` 三个支架；
3. 每个支架读取两个压力点，返回：
   - NodeId、值、StatusCode；
   - DataType 名称（期望 `String`）；
   - SourceTimestamp、ServerTimestamp；
4. 返回结构：

```json
{
  "ok": true,
  "connected": true,
  "url": "opc.tcp://...",
  "namespace_index": 2,
  "namespaces": [{"index": 2, "uri": "..."}],
  "tested_supports": [1, 86, 172],
  "rows": 6,
  "sample": {"左前立柱压力": "33.3", "右前立柱压力": "32.1"},
  "samples": [
    {
      "support": 1,
      "point": "左前立柱压力",
      "node_id": "ns=2;s=shields/1/sensor/left_pressure1",
      "value": "33.3",
      "data_type": "String",
      "status": "Good",
      "source_timestamp": "2026-11-15T16:07:40",
      "server_timestamp": "2026-11-15T16:25:44"
    }
  ],
  "warnings": []
}
```

5. 警告规则：
   - namespace array 中没有 `namespace_index`；
   - DataType 不是 `String`；
   - 任一点值为空或 `"-1"`；
   - 首/中/尾任一支架读取失败。
6. `ok` 仍表示“连接成功”；读取失败放入 `warnings`/`samples`，避免前端误判为完全失败。
7. 前端 `FaceOpcDialog` 展示命名空间、首/中/尾支架样本表和警告；保留原有首支架摘要。

### 4.6 主项目运行时

- 读取路径不变：string NodeId、2 个点、批量 200、poll、60 秒。
- 不改 `points` 校验（仍要求左前/右前两个且顺序固定）。
- 不改采集时间口径（仍用本地时间，与 demo 一致）。
- 可选小改动：`build_targets()` 支持 `index_name_format`，默认 `{index}`，与 demo 的字符串 NodeId 生成保持一致；不改变当前现场结果。

## 5. 兼容性

- 现有 40109/40100（172 架）工作面数据不变；mock 固定回放 40109，不再按面启动。
- 无参数 `opcua_mock_server.bat` 仍回放 40109 172 架，默认端口 4890。
- 现有 `/opc/test` 字段保留，新增字段为向后兼容扩展。
- 现有 `SourceCfg.index_end=172` 默认值保留；只有新建界面的预设会显式写 221。
- 现有 `tests/test_opcua_mock.py` 中“2 支架 × 2 点位”的读取断言继续成立。

## 6. 测试

- mock：
  - 树结构：`Objects/Alz液压支架/1/传感器` 下存在两个中文 BrowseName，ns=2；
  - 左右压力不相等（至少一个支架）；
  - 40109 默认 172 架。
- 主项目：
  - `/opc/test` 对 mock 返回 6 条样本、namespace、DataType=String；
  - 坏 NodeId / 非 string 模式仍返回清晰错误；
  - 现有 OPC UA 读取链路测试继续通过。
- 前端：
  - `npm run check`（typecheck + Vitest + build）；
  - 新建面对话框预设切换后，payload 的 `n_supports`、`index_end`、`step_m`、`url`、`tag` 正确。
- 文档：
  - 更新 `docs/现场与Mock运行.md`、`README.md`、`web/README.md` 的预设、mock 参数和 demo 联调命令。

## 7. 风险与待确认

1. **22 个非契约点位的真实 NodeId 未知**：mock 不建这些点位；如现场需要 24 点位树，需要提供 `point_ids` 后另行扩展。
2. **mock 范围**：固定为 40109 172 架回放；ALZ 221 架现场直接连真实 OPC 服务器，不用 mock 模拟。
3. **新建默认预设**：建议默认 ALZ 现场 221；如果希望保持 40109 为默认，需要确认。
4. **服务端名称**：固定 `yyzj-mock-40109`，不提供改名校验；需要和 UaExpert 截图完全一致时再单独改代码。

## 8. 实施记录（2026-11-15）

- mock 只建 2 个契约点位，不提供 `--full-tree`。
- mock 地址空间已补 `Alz液压支架/{index}/传感器/{point}`，BrowseName/DisplayName 为中文、namespace 为 2；左右压力独立生成。
- mock 固定回放 40109 172 架，固定 1 秒/刀，只保留 `--port`、`--host`；不提供 `--supports`、`--interval`、`--count`、`--face`、`--server-name`。
- 已用 demo 的 `check`/`read`/`discover` 在 172 架范围内验证 mock 的 NodeId、namespace、String 类型和地址空间。
- 新建工作面增加 ALZ 现场/40109 回放预设，默认 ALZ 现场。
- `/opc/test` 已改为首/中/尾抽查，返回 namespace、DataType、StatusCode、SourceTimestamp 和逐点样本；页面显示样本表和警告。
- 测试：`pytest` **81 passed, 1 skipped**；前端 `npm run check`（Vitest 14 例）通过。

## 9. OPC 手动重连（2026-11-16）

问题：OPC 启动晚于 serve 时，采集循环按 `min(30, max(5, refresh_seconds))` 等待，前端空闲 15 秒轮询；最坏约 45 秒才显示“采集中”，期间卡片显示“未连接/未运行”。

处理：

- `FaceRuntime` 增加 `reconnect_event`；
- `_wake_or_sleep` 同时等待检修恢复事件和重连事件；
- 正常采集循环收到重连事件后关闭当前连接，回到外层立即 `connect()`；
- 连接类错误重试从最多 30 秒改为 5 秒；非连接错误仍为 30 秒；
- 新增 `POST /faces/{id}/opc/reconnect`，只唤醒循环，不重启识别内核；
- 首页“更多操作”增加“重连 OPC”；未连接时按 5 秒轮询；
- 卡片状态增加“重连中”，OPC 行显示“连接中”，不再误显示“未运行”。

## 10. 重启入口整理（2026-11-16）

- 卡片“更多操作”移除“重启 serve”；保留“训练模型 / 重连 OPC / 删除工作面”三个工作面级操作。
- 顶部栏“重启 serve”从纯图标改为图标 + 文字，窄屏自动只显示图标。
- 卡片在“待重启”状态下的主按钮“重启 serve 加载”保留，属于当前工作面的下一步操作。
- 重启确认文案明确“所有工作面的采集和任务都会短暂中断”。
