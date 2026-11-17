# OPC 检修暂停与工作面配置界面（修订稿，已确认）

> 2026-11-13。现场 8:00–16:00 检修期间 OPC 无数据；配置改手工 TOML 太繁琐。
>
> 状态：已实施（2026-11-13）。核心后端、前端、serve 重启与测试已落地；
> §8.8 的 P2 可选增强（测试 OPC 连接、重置识别 state、删除 profile、查看源码）尚未实现。
> 本稿在初版基础上补齐时区、检修状态机、热应用字段矩阵、TOML 写入、并发/回滚、
> API 契约和测试矩阵；§14 记录已确认的四项决策。

## 0. 结论与范围

本期解决两件事：

1. 检修窗口内**主动停止 OPC 采集和重连**，到点自动恢复；允许现场手动恢复。
2. 前端提供**工作面配置抽屉**：扫描/编辑 profile、上传历史 xlsx 预填参数、校验并保存 TOML；
   连接/检修类参数保存后只重启该工作面的 OPC 任务。

设计上的三个硬约束：

- **检修只有一个事实源：OPC 采集循环。** 识别内核不再用自己的检修窗口做二次门控。
- **OPC 时间按 UTC 读取，再转换到部署机本地时区判断小时。** 不能拿 naive 本地时间直接相减；
  时区/时间不一致只在前端弹出警告，不写入 profile/config.toml。
- **结构性字段不做热应用。** `id`、`n_supports` 不是“重启即可”，而是换工作区；其余字段按
  §6.1 的矩阵分类。

## 1. 目标

1. 检修窗口内停止 OPC 采集和重连，到点自动恢复；允许手动恢复。
2. 检修判断以 OPC server 时间为基准，同时显示本地时间与偏差，避免两边时钟不一致。
3. 前端提供工作面配置界面：表单编辑 profile、上传 xlsx 自动识别参数、保存 TOML。
4. 连接/检修参数保存后只重启该工作面的 OPC 任务，不重启整个 `serve`。
5. 所有保存/热应用有明确的校验、备份、回滚和审计日志。

## 2. 非目标

- 不在本期内实现「新建工作面免重启」：新增 profile、修改 `id`/`n_supports` 等结构性变更
  仍提示重启，且 `id`/`n_supports` 对已有 profile 不允许修改。
- 不在 UI 内触发 bootstrap/训练；上传 xlsx 后仍按现有流程训练模型。
- 不实现登录/权限，服务仍只部署在内网；但要限制可写路径、上传大小和模型路径范围。
- 不做 profile 删除 UI/API：本期只支持新建/编辑；删除文件仍需手工操作并重启 `serve`。
- 不改 RF_LSTM / LightGBM / PINN / PB_HGB / 切刀识别模型的算法和文件格式。
- 不改变大屏四个面板的布局和视觉形式。

## 3. 现状（设计依据）

- 检修目前只在识别内核里按采集时间抑制候选刀，OPC 仍持续连接/重连：
  `yyzj/ingest/recognizer/service.py:267-274, 299-306`。
- OPC 采集时间由 `datetime.now()` 生成，是 naive 本地时间；
  没有读取 `ServerStatus.CurrentTime`：`yyzj/ingest/opcua/client.py:87-100`。
- `OpcTasks` 只有 `start` / `stop` / `activate`，没有 `restart`；`start` 不等待识别内核初始化结果：
  `yyzj/server/opc_tasks.py:26-45`。
- 识别内核的 state 对 `supports`、`advance`、`decision_minutes`、压力预处理有强一致性校验；
  已有候选刀时 `start_cut` / `base_distance_m` 也不能改：
  `yyzj/ingest/recognizer/service.py:80-93`。
- `_finish_minute` 会为缺失的判断周期补空 bin，并只保留最后 80 个：
  `yyzj/ingest/recognizer/service.py:196-210`。停采 8 小时后直接恢复会污染特征窗口。
- `tomli` 只读；仓库没有 TOML writer 依赖（`pixi.toml:46`、`requirements.txt:14`）。
- 前端 OPC 胶囊只区分 `connected`，没有检修/时钟状态：
  `web/src/views/dashboard/components/ScreenHeader.vue:110-113`。
- `datas/40109总推进距离矿压数据.xlsx` 有 3 个 sheet；首个数据 sheet 为 422 刀、
  175 列（172 个支架列 + 3 个元数据列），最后一刀 422、推进距离 365.03 m，
  `step ≈ 0.865`。

## 4. 关键设计决策

| 决策 | 选择 |
| --- | --- |
| 检修判断位置 | OPC 采集循环；识别内核 `maintenance_enabled=False` |
| 时间基准 | OPC UA `CurrentTime`（UTC）→ 部署机本地时区；不一致只告警，不写配置 |
| 长停采后的识别状态 | 保留 `bins` 热启动；不补检修空窗；清空 `minute_history`；复位 `active`/`pending` |
| 手动恢复 | `mode="resume"`，`until=下一次检修开始`；`asyncio.Event` 立即唤醒 |
| 热应用 | 按 §6.1 白名单；结构性字段只保存不应用；`id`/`n_supports` 不可改 |
| TOML 写入 | `tomlkit` 保留注释/未知键；临时文件→重新解析→备份→原子替换 |
| 并发 | 每面一把锁；profile 用 SHA-256 revision 做乐观并发 |
| 新 profile | 只保存，必须重启 `serve`；state 路径必须唯一；首次使用需 bootstrap |
| xlsx | 只解析/保存文件并返回建议，不直接改运行中的面；上传文件不覆盖已有文件 |

## 5. 检修暂停

### 5.1 状态机

每个工作面维护一个检修状态：

```text
                 ┌──────────────── auto ────────────────┐
                 │                                      │
          [collecting] --(进入窗口)--> [paused] --(到点)--> [collecting]
                 ^                         │
                 │                         ├─(action=resume)─> [manual_resume]
                 │                         │                         │
                 └──────(action=auto 且不在窗口)──────────────────────┤
                                                                     │
          [manual_resume] --(到达下一次检修开始)--> [paused] <────────┘
```

状态定义：

- `auto`：默认。OPC 时间在检修窗口内就暂停，否则采集。
- `paused`：连接已关闭，采集任务在等待到点或手动恢复。
- `manual_resume`：本次检修内手动恢复；到下一次检修开始自动回到 `auto`。

规则：

1. 进入窗口：关闭 OPC 连接，停止读取和重连，`connected=false`，`maintenance.paused=true`；
   识别内核执行 `pause_for_maintenance()`。
2. 离开窗口：重新连接后、读取第一行前执行 `resume_after_maintenance()`，再恢复采集。
3. `0/0` 表示不暂停；支持跨零点（如 22–6）。起止小时必须是 0–23；非 0 时不允许起止相同。
4. 暂停期间只按 30 秒粒度检查是否到点；手动恢复/恢复自动通过 `asyncio.Event` 立即唤醒。
5. 暂停期间不得进入重连日志分支；`serve.log` 不应出现反复重连。
6. `serve` 重启后手动覆盖丢失，回到 `auto`；文档和 UI 要明确这一点。

### 5.2 OPC 时间

#### 读取

- 连接成功后读取标准节点 `ServerStatus.CurrentTime`（`i=2258`）。
- 推荐每轮采集都读取一次该节点（额外一次 `read_value`，开销可忽略）；至少每 10 分钟刷新一次，
  必须保证时钟变化能在 10 分钟内反映。
- `ServerStatus.CurrentTime` 按 OPC UA 规范是 **UTC**。asyncua 通常返回带 `tzinfo` 的 datetime；
  若返回 naive，按 UTC 处理并记录一次性警告。
- 读取失败不应导致 OPC 数据采集失败：保留上次偏移，设置 `clock.error`，`clock.source` 转为
  `cached` 或 `local`。

#### 计算

```python
opc_utc = server_time.astimezone(timezone.utc)      # naive 时按 UTC
now_utc = datetime.now(timezone.utc)
offset = opc_utc - now_utc                         # 时钟差，可正可负
opc_local = (datetime.now(timezone.utc) + offset).astimezone(plant_tz)
maintenance_hour = opc_local.hour
```

`plant_tz` 固定取部署机本地时区：

```python
plant_tz = datetime.now().astimezone().tzinfo
```

**不新增 `[app] timezone`，也不把时区/偏差写回 profile 或 `config.toml`。**
时区或时间不一致只在 `/opc/status` 和前端弹出警告，由现场确认 OPC server 时区/校时；
`opc_clock.json` 只是运行缓存，可删除/重建，不属于用户配置文件。

告警判定：

- `|offset_seconds| >= 60`：普通时钟偏差警告；
- `|offset_seconds| >= 1800` 且与整数小时的差在 300 秒内：判定为“疑似时区不一致”，
  显示“OPC 与本地相差约 N 小时，疑似时区不一致；请确认 OPC server 时区/校时”，
  同时给出原始 OPC 时间和本地时间；
- `source="local"`：显示“未同步 OPC 时间，检修按本机时间判断，请校时”；
- `source="cached"` 且 `stale=true`：显示“OPC 离线，使用上次同步时间”。

#### 持久化

路径：`<workspaces_dir>/<face_id>/opc_clock.json`（即 `cfg.var_dir / "opc_clock.json"`）。

```json
{
  "version": 1,
  "server_url": "opc.tcp://192.168.54.22:60020",
  "offset_seconds": 1.2,
  "synced_at": "2026-11-13T09:59:30+08:00",
  "opc_time": "2026-11-13T10:00:01+08:00",
  "local_time": "2026-11-13T09:59:59+08:00"
}
```

规则：

- 原子写（临时文件 + `os.replace`），最多每 10 分钟落盘一次；偏移变化超过 5 秒时立即落盘。
- 加载时校验 `server_url`；URL 不一致则忽略旧偏移，避免换了 OPC server 还用旧时钟。
- `synced_at` 超过 24 小时且 OPC 离线时，`clock.stale=true`，检修判断仍可用缓存偏移，
  但 UI 必须提示“使用上次同步时间”。
- 从未同步过：`clock.source="local"`，`clock.opc=null`，按部署机本地时间判断，
  UI 提示需要校时。

#### 显示

`/opc/status` 返回：

- `clock.local`：部署机本地时间（不是浏览器时间）；
- `clock.opc`：按上次偏移估算的 OPC 时间，已转换到 `plant_tz`；
- `clock.offset_seconds`：`opc - local`；
- `clock.source`：`opc` / `cached` / `local`；
- `clock.synced_at`、`clock.stale`、`clock.error`、`clock.warning`。

前端在 OPC 弹层显示“本地时间 / OPC 时间 / 偏差”；按上面的判定显示普通偏差警告、
疑似时区不一致警告或未同步提示。警告只影响展示，不修改 profile/config.toml，
也不阻断采集或检修判断（检修仍按当前可用的 OPC/本地时间执行）。

### 5.3 识别内核的 pause/resume

OPC 面的 `CutService` 使用 `maintenance_enabled=False` 构造，避免和循环的检修判断重复。
`CutService` 新增：

- `pause_for_maintenance()`：
  - 丢弃未完成的 `pending` 分钟（避免检修前的半分钟数据污染恢复后的第一刀）；
  - `active=False`、`quiet=0`、`active_peak=0`；
  - `maintenance_gap=True`、`maintenance_paused_at=last_minute`；
  - 保存 state。
- `resume_after_maintenance()`：
  - 清空 `minute_history`（方向证据只应看最近 60 分钟）；
  - 保留 `bins` 作为热启动（不要清空，否则 warmup 36×5 分钟 = 3 小时不识别）；
  - `pending=None`，`active=False`、`quiet=0`、`active_peak=0`；
  - 保持 `maintenance_gap=True`；
  - 保存 state。
- `_finish_minute`：
  - 第一次恢复后的判断周期，若 `maintenance_gap=True`，**跳过空 bin 补窗**，直接追加当前记录；
  - 追加后设 `maintenance_gap=False`，再调用 `_decision`；
  - 非判断周期的分钟只追加 `minute_history`，不清除 gap 标记。
- `CutService.__init__`：
  - 新增 `maintenance_enabled: bool = True`；OPC 循环传 `False`；
  - 旧 state 通过 `setdefault` 补齐 `maintenance_gap=False`、`maintenance_paused_at=None`。

限制：恢复后的前几刀使用的是检修前的 `bins` 作为历史窗口，模型特征可能略旧；
这是“不重新 warmup”与“特征新鲜度”之间的折中，需在验收中观察首刀准确性。

### 5.4 手动恢复

接口：`POST /api/v1/opc/maintenance?face=<id>&action=resume|auto`

覆盖状态放在 `FaceRuntime`，不要放在任务闭包里：

```python
@dataclass
class FaceRuntime:
    ...
    maintenance: dict = field(default_factory=lambda: {
        "mode": "auto",          # auto | resume
        "until": None,           # ISO 时间；下一次检修开始
    })
    maintenance_event: asyncio.Event = field(default_factory=asyncio.Event)
```

规则：

- `action=resume`：
  - 若 OPC 任务未运行（`active` 模式未激活或初始化失败）→ 409；
  - `mode="resume"`，`until=下一次检修开始`（OPC 本地时间）；
  - 设置 `maintenance_event`，让暂停等待立即醒来并重连；
  - UI 显示“已手动恢复，下次检修开始时自动暂停”。
- `action=auto`：
  - `mode="auto"`、`until=None`；
  - 设置 `maintenance_event`，立即按当前窗口重新判断；在窗口内则立刻断开。
- `until` 的计算：取 `now` 之后最近一次 `maintenance_start_hour`；跨零点同样适用。
- 修改检修小时、保存 profile、`serve` 重启：清除覆盖回到 `auto`。
- 暂停时 OPC 时间无法刷新，若检修期间 OPC server 时间被修改，系统只能在下次连接时修正；
  验收要区分“连接中修改”和“暂停中修改”。

### 5.5 状态接口

`GET /api/v1/opc/status` 保留现有字段，新增：

```json
{
  "task_running": true,
  "maintenance": {
    "enabled": true,
    "start_hour": 8,
    "end_hour": 16,
    "in_window": true,
    "paused": true,
    "manual_resume": false,
    "override_until": null,
    "next_start": "2026-11-14T08:00:00+08:00",
    "next_resume": "2026-11-13T16:00:00+08:00"
  },
  "clock": {
    "local": "2026-11-13T10:00:00+08:00",
    "opc": "2026-11-13T10:00:01+08:00",
    "offset_seconds": 1.2,
    "source": "opc",
    "synced_at": "2026-11-13T09:59:30+08:00",
    "stale": false,
    "error": null,
    "warning": null
  },
  "paused_at": "2026-11-13T08:00:12+08:00"
}
```

约定：

- `maintenance.paused` 与 `connected` 是两回事：检修暂停时 `connected=false`、
  `maintenance.paused=true`，前端不能按故障处理。
- `next_resume` 只在暂停时有值；`override_until` 只在手动恢复时有值。
- `task_running` 来自 `OpcTasks.active_ids()`；初始化失败时也应为 `false`，并带 `last_error`。
- 所有新时间字段用带时区的 ISO 8601；旧字段 `last_read_at` 保持原格式。

### 5.6 日志

- 进入/离开检修：INFO，记录 face、OPC 时间、本地时间、窗口。
- 手动恢复/恢复自动：INFO，记录 face、操作、OPC 时间、本地时间。
- 时钟同步：连接成功 INFO；日常刷新 DEBUG；偏差变化超过 60 秒 WARNING。
- 暂停期间不要每 30 秒打重连错误；最多每 10 分钟一条 DEBUG。
- profile 保存/热应用/回滚：INFO，记录 face、文件、字段、结果。

## 6. 热重启 OPC

### 6.1 字段变更影响矩阵

| 字段 | 影响 | 行为 | 前置校验/说明 |
| --- | --- | --- | --- |
| `id` | URL/WS/工作区/DB 路径 | **禁止修改** | 换 id 只能新建 profile/工作区 |
| `name` | 显示名称 | 立即更新运行时，不重启任务 | 无 |
| `n_supports` | DB/模型/点位/state | **禁止修改** | 换 id 或重置工作区 |
| `step_m` | 识别 advance、预测目标距离 | state 存在时拒绝保存；无 state 时只保存，需重启 | state.advance 必须一致；否则需重置 state |
| `history_xlsx` | bootstrap / mock replay | 立即保存，不重启 | 运行中的 OPC 不读它；仅影响 bootstrap/sim |
| `algorithms` | Service 加载的算法集合 | 只保存，需重启 `serve` | 至少 1 个且已注册 |
| `source.url` | OPC 连接 | 热重启该面 OPC | 必须是 `opc.tcp://` |
| `source.namespace_index` | NodeId | 热重启 | >= 0 |
| `source.timeout_seconds` | 连接/请求超时 | 热重启 | > 0 |
| `source.node_id_mode` | NodeId 模式 | 只读 `string` | 当前只支持 string |
| `source.node_id_template` | NodeId | 热重启 | 只允许已支持占位符；必须含 `{index}` 和 `{point_id}`/`{point}` |
| `source.index_start/end/step` | 采集支架范围 | 热重启 | `len(range(start, end+1, step)) == n_supports` |
| `source.points` | 压力列名 | **只读** | 必须恰好 `["左前立柱压力", "右前立柱压力"]` |
| `source.point_ids` | NodeId 后缀 | 热重启 | 两个点都必须有映射 |
| `source.refresh_seconds` | 采集周期 | 热重启 | >= 1 |
| `source.time_step_seconds` | mock 时钟步进 | 仅 mock 可编辑，热重启 | 生产面只读 0；否则会伪造采集时间 |
| `source.advance_per_cut_m` | 兼容字段，当前未使用 | 保留，不暴露 | 新文件建议与 `step_m` 一致 |
| `source.tag` | `cuts.source` 来源标记 | 生产面只读；mock 可编辑 | 防止 `tag=mock` 让 `purge_sim` 误删真实数据 |
| `recognizer.model` | 识别模型 | 优先只重启 OPC；不可行时只保存并重启 `serve` | 新模型可加载、`feature_names` 与当前模型一致、state 兼容 → 只重启 OPC；否则返回 `restart_required` |
| `recognizer.state` | 识别进度 | 只保存，不热应用 | 每个 profile 必须唯一；变更需确认重置进度 |
| `recognizer.decision_minutes` | 判断周期 | state 存在时拒绝保存；无 state 时只保存，需重启 | 整除 60；与 state 一致 |
| `recognizer.start_cut` | 起始刀号 | state 已有 events 时拒绝保存；无 events 时可保存，需重启 | state 与 DB 最大刀号都要检查 |
| `recognizer.base_distance_m` | 起始距离 | state 已有 events 时拒绝保存；无 events 时可保存，需重启 | 同上 |
| `recognizer.maintenance_start/end_hour` | 检修窗口 | 热重启 | 0–23；0/0 关闭；支持跨零点 |
| `recognizer.pressure_min/max/fill_value` | 预处理口径 | state 存在时拒绝保存；无 state 时只保存，需重启 | 与 state 一致；改口径需重建 state |
| `recognizer.threshold/min_gap_bins/valid_ratio_min` | 判定覆盖 | 热重启 | 0–1 / >=0 / 0–1；留空用模型内置值 |

“只保存，不热应用”的字段，API 必须在保存后返回 `restart_required`，并在错误/警告中说明
是否需要重建 state；UI 显示明确提示，不能静默当作已生效。

### 6.2 `OpcTasks.restart` 流程

新增 `OpcTasks.restart(face_id) -> RestartResult`，并在每个面一把锁：

1. 获取该面的配置锁（与 profile 保存、`activate` 互斥）。
2. 解析并校验新 profile；确认 `id` 与当前面一致、`n_supports` 未变。
3. 计算与运行时 `rt.cfg` 的差异，按 §6.1 分类：
   - 有 `blocked` 字段 → **拒绝保存，返回 422**（`id`/`n_supports` 等必须新建工作区）；
   - 有 `restart_required` 字段 → 只保存，不热应用，不停止任务，返回 `restart_required`；
   - 只有 `display` 字段 → 原地更新 `rt.cfg`/`registry.cfg.faces[id]`，不重启；
   - 只有 `hot` 字段 → 继续热应用。
   不允许“部分热应用 + 部分等重启”，避免运行时与文件处于混合状态。
4. 热应用前校验：
   - `CutService` 的 state 兼容性（supports/advance/decision/pressure/start_cut）；
   - `OpcUaReader.build_targets(new_cfg.source)` 不抛错；
   - `recognizer.model` 存在且可加载；如果本次切换了模型，加载新旧模型并比较
     `feature_names`：一致且 state 兼容 → 允许只重启 OPC；不一致 → 不热应用，
     返回 `restart_required`（重启 `serve`/重建 state）。模型加载失败按错误处理。
5. 停止旧任务：协作式停止，等待当前 `recognizer.ingest` 线程完成；不要只 `task.cancel()`。
6. 原地更新 `rt.cfg` 的非结构性字段（保持与 `rt.svc.cfg` 同一对象），更新
   `registry.cfg.faces[id]`。
7. 启动新任务；等待初始化结果（`make_recognizer`、`OpcUaReader` 构造）。
   建议把 `make_recognizer`/`OpcUaReader` 构造移到 `start` 前同步等待，或在 loop 内用
   `ready` Event/Future 回传：
   - 初始化失败 → 回滚 `rt.cfg`/`registry.cfg`，重启旧任务，返回 409；
   - 初始化成功但连接失败 → 保留新配置，返回 200 + `connected=false` + `error`，
     由任务按重连策略继续。
8. 记录审计日志并返回结果。

返回：

```json
{
  "face": "alz-40109-opc-mock",
  "restarted": true,
  "connected": true,
  "error": null,
  "applied_fields": ["source.url", "recognizer.maintenance_start_hour"],
  "restart_required": []
}
```

### 6.3 `active` 模式

- `opc_mode="all"`：只重启目标面，其他面任务不受影响。
- `opc_mode="active"`：只有当前激活面有任务；编辑非激活面时只保存，不启动任务，
  返回 `restarted=false, reason="inactive"`，并提示“下次激活时使用新配置”。
- `background=false` / `no_ingest=true`（测试）不启动任务，返回 `restarted=false, reason="disabled"`。

### 6.4 失败回滚

- 保存文件失败：不停止旧任务。
- 新任务初始化失败：恢复旧 `rt.cfg`/`registry.cfg.faces[id]`，重启旧任务；文件保留新版本并备份旧版本。
- 新任务连接失败：不回滚（配置可能正确，只是网络/服务未就绪），状态显示错误。
- 回滚失败：返回 500，状态置为 `task_running=false` + `last_error`，提示人工检查。

## 7. 配置界面

### 7.1 profile 生命周期与文件命名

- 目录：`cfg.profiles_dir`（即 `--faces-dir` / `YYZJ_FACES_DIR` / `[app].faces_dir`）。
- 一个文件 = 一个工作面；文件名为 `<id>.toml`，`id` 必须与文件名 stem 一致。
- `id` 对已有 profile **不可修改**；新建时校验 `^[A-Za-z0-9_-]{1,64}$`。
- 列表直接扫描 `*.toml`，与 `FaceRegistry` 合并：
  - 文件存在但未加载 → `loaded=false`，提示需重启；
  - 运行时存在但文件缺失 → `file_missing=true`，提示文件被删除；
  - 解析失败 → `valid=false` + 错误信息，不回 500，不影响其他行。
- 备份文件 `<file>.bak` 不参与扫描。
- 本期不做删除；手工删除文件后重启 `serve`，工作区/DB 保留。

### 7.2 表单分组

1. **基本信息**：`id`（已有只读）、`name`、`n_supports`（已有只读）、`step_m`、启用的算法、
   `history_xlsx`（只读，由上传设置）。
2. **OPC 连接**：`url`、`namespace_index`、`timeout_seconds`、NodeId 模板、支架范围
   `index_start/end/step`、点位（只读）与点位/NodeId 后缀表、`refresh_seconds`、`tag`
   （生产只读）、`time_step_seconds`（仅 mock）。
3. **识别与检修**：`model`、`state`（高级/只读派生）、`decision_minutes`、`start_cut`、
   `base_distance_m`、检修起止小时、压力预处理参数。
4. **历史数据**：上传 xlsx，展示识别结果（sheet、支架数、刀数、最后一刀、推进距离），
   自动预填 `n_supports` / `step_m` / `start_cut` / `base_distance_m` / `history_xlsx`。
5. **高级**：`threshold`、`min_gap_bins`、`valid_ratio_min`；`advance_per_cut_m` 只读/隐藏。

每个字段旁显示影响标记：`需重启 serve`、`需重建识别 state`、`仅 mock`、`只读`。
`n_supports` 变更、`state` 变更、`start_cut` 变更在 UI 上必须是强警告。

### 7.3 新建/编辑流程

**新建**：

- 顶部“新建工作面”按钮；弹窗输入 `id`、`name`，默认“复制现有 profile”
  （选择一个现有 profile 作为模板），也可切换为“空白新建”。
- 复制时只复制结构字段，**state 路径必须重新派生**：
  `<workspaces_dir>/<id>/recognizer_state.json`。
- `history_xlsx` 为空时提示“首次使用前请上传历史表并 bootstrap”。
- 保存调用 `POST /profiles`，始终返回 `restart_required=true`；本进程不热加载。
- 重启后出现在 `/faces`；首次使用需执行：
  `python run.py bootstrap --face <id> --algorithm ...`（UI 显示命令，不代执行）。

**编辑**：

- 选中文件后 `GET /profiles/{id}` 加载；显示文件路径、mtime、revision、运行状态。
- 表单 dirty 时，切换 profile/关闭抽屉/刷新页面要二次确认。
- 保存前调用 `POST /profiles/validate`；展示错误、警告和影响（热应用/需重启/被阻止）。
- 保存调用 `PUT /profiles/{id}`，带 `revision`；冲突时提示重新加载。
- 保存成功后刷新 `/faces`、`/opc/status`；有 `restart_required` 时显示持久 banner。

### 7.4 xlsx 上传

- 接口：`POST /api/v1/profiles/xlsx?filename=<safe_name>&target=<id|new>`，原始字节，
  `Content-Type: application/octet-stream`；`target` 可选，缺省 `new`，新建 profile 时也传 `new`。
  使用 `target` 而不是 `face`，避免和前端 axios 拦截器自动追加的 `face` 参数冲突。
- 限制：仅 `.xlsx`、最大 20 MB；文件名取 basename，拒绝路径分隔符；不覆盖已有文件。
- 保存路径：`datas/uploads/<target>/<YYYYMMDD-HHMMSS>-<safe_name>.xlsx`。
- 解析：
  - 用 openpyxl/pandas 在线程中解析；
  - 在前 10 行中找包含“相对刀数”的表头；在多个 sheet 中找第一个可解析的；
  - 复用 `data.load_history` 的列识别规则（相对刀数 / 推进距离/m / 进刀时间 / `1#..N#`）；
  - 统计支架列数、刀数、首末刀、最后推进距离、缺失/无效值数量。
- 建议值：
  - `n_supports` = 支架列数；
  - `step_m` = 推进距离差分的中位数（无差分时用 `last_distance / last_cut`，保留 3 位）；
  - `start_cut` = `max(DB max_cut, last_cut) + 1`；
  - `base_distance_m` = 对应最后一刀的推进距离；
  - `history_xlsx` = 返回的相对路径。
- 40109 预期：172 台、422 刀、最后一刀 422、365.03 m、`step_m=0.865`、
  `start_cut=423`、`base_distance_m=365.03`。
- 如果上传的支架数与当前运行面不同，UI 必须提示“这属于结构性变更，建议新建工作面”，
  不能只预填后直接保存。

### 7.5 校验规则

**错误（阻断保存或热应用）**：

- `id` 格式、文件名 stem、重复 id、已有 profile 修改 id。
- `n_supports` 非正整数、已有 profile 修改 `n_supports`。
- `index_start/end/step` 实际数量不等于 `n_supports`。
- `points` 不是恰好两个且顺序为左右前立柱压力；`point_ids` 缺映射。
- `node_id_template` 含未知占位符，或缺 `{index}`、`{point_id}`/`{point}`。
- `url` 不是 `opc.tcp://`；`namespace_index<0`；`timeout<=0`；`refresh<1`；`index_step<1`。
- 检修小时不在 0–23；非 0 时起止相同。
- `decision_minutes` 不能整除 60。
- `start_cut<1`；`base_distance_m<0`；`step_m<=0`。
- `pressure_min>=pressure_max`；`fill_value` 不在范围内；`threshold` 不在 0–1；
  `min_gap_bins<0`；`valid_ratio_min` 不在 0–1。
- `algorithms` 为空或含未注册算法。
- `history_xlsx` 列数与 `n_supports` 不一致（新建/bootstrap 时）。
- 两个 profile 使用同一个解析后的 `recognizer.state`。
- state 与 `n_supports`/`step_m`/`decision_minutes`/压力参数不一致；已有 events 时
  `start_cut`/`base_distance_m` 不一致。
- 新 profile 或本次切换了 `model` 时，`model` 文件不存在或不可加载；仅编辑其他字段
  且 `model` 未变时降为警告。
- 模型 `feature_names` 与当前模型不一致时不算保存错误：允许保存，但返回
  `restart_required`，提示重启 `serve`/重建 state，不能只重启 OPC。

**警告（可保存，但 UI 必须显示）**：

- 模型文件存在，但无法确认其支架数/特征是否匹配（当前模型文件没有 supports 元数据）。
- `history_xlsx` 不存在（已有运行面）。
- profile 含未识别键（`_profile_from_dict` 的 unknown keys）。
- `DB max_cut >= start_cut`，可能导致新刀号冲突。
- `tag="mock"` 的面已有 `opcua` 数据，或 `time_step_seconds>0` 出现在生产面。
- 启用了 PINN 但该面没有模型包。
- 首次保存新 profile 后尚未 bootstrap。

### 7.6 保存、并发与备份

- `revision = "sha256:" + sha256(file_bytes).hexdigest()`；`GET` 返回，`PUT` 必须带。
- `PUT` 的 `revision` 不匹配 → 409 + `current_revision`；前端提示重新加载。
- `POST` 已存在同 id 或同文件 → 409。
- 写入流程：
  1. 读取现有文件（新 profile 用模板）；
  2. `tomlkit` 按字段 patch，保留注释、顺序和未知键；
  3. 写同目录临时文件（`.tmp`），`flush` + `fsync`；
  4. 用 `_profile_from_dict` 重新解析临时文件，确认 id/字段合法；
  5. 备份原文件为 `<file>.bak`；
  6. `os.replace` 原子替换；
  7. 返回新 revision。
- 任一步失败：删除临时文件，保留原文件，返回 422/500。
- `tomlkit` 对 `None` 值（threshold/min_gap_bins/valid_ratio_min）要删除键，不能写 TOML null。
- 新 profile 用 `configs/faces.example/alz-40180-opc-prod.toml` 作为模板，替换
  id/name/state/history/model 等字段，并替换文件头注释中的工作面/矿名示例。

### 7.7 前端交互

- 顶栏新增“工作面配置”按钮（复用 `settings-btn` 风格）；打开右侧抽屉。
- 抽屉左侧 profile 列表，显示 id/name/n_supports/url/tag/loaded/running/restart_required/错误。
- 右侧表单用 `el-tabs` 或分组折叠；字段旁显示影响标记。
- OPC 弹层新增：
  - 状态：已连接 / 未连接 / 检修暂停 / 未运行；
  - 本地时间 / OPC 时间 / 偏差；
  - `clock.warning` 文案（普通偏差 / 疑似时区不一致 / 未同步 / 使用缓存）；
  - 检修窗口、下次恢复/下次开始；
  - “立即恢复采集”/“恢复自动暂停”按钮。
- 保存流程：validate → 显示影响与确认（尤其热重启）→ PUT → 结果 toast/banner → 刷新状态。
- xlsx 上传：`el-upload` 自定义请求；展示摘要和建议；“应用建议”只改表单，不自动保存。
- 未保存保护：切换 profile、关闭抽屉、刷新页面均二次确认。
- 新 profile 保存后显示“需重启 serve”和 bootstrap 命令。
- 有 `restart_required` 时显示持久 banner 和“立即重启 serve”按钮；点击后走 §7.8，
  202 时弹“服务重启中”并轮询 `/healthz`，409 时提示手动重启 `serve.bat`。

### 7.8 serve 重启

适用：新建 profile、修改 `algorithms`、模型特征不兼容等必须重启整个进程的变更。

原则：**不强杀进程**。走 uvicorn 优雅退出 + `serve.bat`/launcher 守护重启；
未检测到守护进程时不自退，返回 409，由用户手动重启，避免服务停掉后无法自动恢复。

退出码约定：`75 = 请求重启`（内部常量，不是 HTTP 状态码）。

流程：

1. 前端保存后得到 `restart_required`，显示持久 banner 和“立即重启 serve”按钮。
2. 用户确认后调用 `POST /api/v1/system/restart`，body
   `{"confirm": true, "reason": "profile:alz-40109-opc-mock"}`。
3. 后端检查 `YYZJ_SUPERVISED=1`：
   - 未设置 → 409，提示“请关闭 serve 窗口并重新运行 serve.bat”，服务继续用旧配置运行；
   - 已设置 → `app.state.restart_requested=True`，返回 202，然后用后台任务延迟 0.5 秒设置
     `app.state.uvicorn_server.should_exit=True`。
4. uvicorn 触发 lifespan shutdown：`OpcTasks.stop_all()`、`registry.close()`、WebSocket 关闭；
   `uvicorn.Config(..., timeout_graceful_shutdown=10)` 兜底。
5. `yyzj/server/__main__.py` 在 `server.run()` 返回后检查 `restart_requested`，
   返回 `RESTART_EXIT_CODE=75`。
6. `scripts/launch.py` 以 `--restart-exit-code 75 --max-restarts 5 --restart-delay 2` 运行；
   子进程返回 75 时等待 2 秒再启动新进程，最多 5 次；超过则退出，由 `serve.bat` 暂停。
7. 前端显示“服务重启中”，每 1.5 秒轮询 `/api/v1/healthz`，最多 60 秒；`/healthz` 增加
   `boot_id`（进程启动时生成），前端等待 `boot_id` 变化，避免把旧进程的 200 当成恢复。
   恢复后刷新 `/faces`、`/opc/status` 和 profile 列表；超时提示检查 serve 控制台。

`serve.bat` 改为：

```bat
rem Restart serve on exit code 75 (profile changes that require a full restart).
"%PY%" scripts\launch.py --restart-exit-code 75 --max-restarts 5 --restart-delay 2 -- run.py serve %*
```

`launch.py` 在 `--restart-exit-code` 模式下设置 `YYZJ_SUPERVISED=1`，并复用现有 Job Object：
console 关闭/Ctrl+C 仍然杀掉整棵树，不会留下孤儿进程；每个新子进程都要重新
`AssignProcessToJobObject`。

`yyzj/server/__main__.py` 从 `uvicorn.run(...)` 改为：

```python
config = uvicorn.Config(app, host=args.host, port=args.port, log_level="info",
                        ws_ping_interval=20, timeout_graceful_shutdown=10)
server = uvicorn.Server(config)
app.state.uvicorn_server = server
server.run()
return RESTART_EXIT_CODE if getattr(app.state, "restart_requested", False) else 0
```

为什么不用其他路线：

- **不 `os._exit`/强杀**：可能丢 SQLite 写入、OPC state、WebSocket 清理。
- **不做进程内 app/registry 重建**：多面 `Service`/`Db`/OPC/WebSocket/lifespan 都要重新接管，
  复杂度和回归风险远高于重启进程。
- **不用 uvicorn `--reload`**：会因任意文件变化重启，且需要 import string，不适合生产。
- **不把“手动重启”作为主路径**：现场体验差；只在没有守护进程时兜底。

## 8. 接口

所有接口在 `/api/v1` 下；`face` 查询参数沿用现有约定，缺省 `default_face`。

### 8.1 通用约定

- 请求/响应 JSON 使用 UTF-8；时间用带时区 ISO 8601（新字段）。
- 校验错误统一返回 `422`：
  ```json
  {
    "detail": "配置校验失败",
    "errors": [{"field": "source.index_end", "message": "..."}],
    "warnings": [{"field": "recognizer.model", "message": "..."}]
  }
  ```
- 冲突统一返回 `409`，带 `current_revision` 或当前状态。
- 所有写操作记审计日志（face、文件、字段、结果、客户端 IP）。

### 8.2 Profile API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/profiles` | 扫描 profile 文件并与运行态合并 |
| GET | `/profiles/{id}` | profile 详情 + 运行时摘要 + revision |
| POST | `/profiles` | 新建并校验；始终返回需重启 |
| POST | `/profiles/validate` | 只校验，不写文件 |
| PUT | `/profiles/{id}` | 修改并校验；按矩阵热应用/提示重启 |
| POST | `/profiles/xlsx?filename=&target=` | 上传 xlsx，解析并保存文件，返回建议 |

路由声明顺序：`/profiles/validate`、`/profiles/xlsx` 必须在 `/profiles/{id}` 之前。

`POST /profiles` 不需要 `revision`；`PUT /profiles/{id}` 必须带 `revision`；
`POST /profiles/validate` 的 `revision` 可选，仅用于提示“正在校验的文件已变化”。

`GET /profiles` 单项：

```json
{
  "file": "alz-40109-opc-mock.toml",
  "id": "alz-40109-opc-mock",
  "name": "ALZ 40109 工作面（OPC mock 回放）",
  "n_supports": 172,
  "url": "opc.tcp://127.0.0.1:4890",
  "tag": "mock",
  "mtime": "2026-11-13T10:00:00+08:00",
  "revision": "sha256:...",
  "valid": true,
  "error": null,
  "warnings": [],
  "loaded": true,
  "running": true,
  "active": true,
  "file_missing": false,
  "restart_required": []
}
```

`GET /profiles/{id}`：

```json
{
  "profile": {
    "id": "alz-40109-opc-mock",
    "name": "...",
    "n_supports": 172,
    "step_m": 0.865,
    "history_xlsx": "datas/40109总推进距离矿压数据.xlsx",
    "algorithms": ["RF_LSTM", "LightGBM", "PB_HGB"],
    "source": {"type": "opcua", "url": "...", "point_ids": {}},
    "recognizer": {"model": "...", "state": "...", "maintenance_start_hour": 0}
  },
  "file": "alz-40109-opc-mock.toml",
  "revision": "sha256:...",
  "mtime": "2026-11-13T10:00:00+08:00",
  "loaded": true,
  "running": true,
  "runtime": {
    "face_id": "alz-40109-opc-mock",
    "db_max_cut": 422,
    "state": {"path": "...", "exists": true, "events": 0, "last_minute": "..."}
  },
  "restart_required": [],
  "warnings": [],
  "unknown_keys": []
}
```

`POST /profiles/validate` 请求体 = `ProfilePayload`（见下），`revision` 可选；响应：

```json
{
  "ok": false,
  "errors": [{"field": "source.index_end", "message": "支架范围数量 171 与 n_supports=172 不一致"}],
  "warnings": [],
  "normalized": { "...": "..." },
  "impact": {
    "display": ["name"],
    "hot": ["source.url"],
    "restart_required": ["algorithms"],
    "blocked": ["n_supports"]
  }
}
```

`ProfilePayload`：

```json
{
  "id": "alz-40109-opc-mock",
  "name": "...",
  "n_supports": 172,
  "step_m": 0.865,
  "history_xlsx": "datas/...",
  "algorithms": ["RF_LSTM", "LightGBM", "PB_HGB"],
  "source": {
    "type": "opcua",
    "url": "opc.tcp://127.0.0.1:4890",
    "namespace_index": 2,
    "timeout_seconds": 15,
    "node_id_mode": "string",
    "node_id_template": "ns={namespace};s=shields/{index}/sensor/{point_id}",
    "index_start": 1,
    "index_end": 172,
    "index_step": 1,
    "points": ["左前立柱压力", "右前立柱压力"],
    "point_ids": {"左前立柱压力": "left_pressure1", "右前立柱压力": "right_pressure1"},
    "refresh_seconds": 1,
    "time_step_seconds": 300,
    "advance_per_cut_m": 0.865,
    "tag": "mock"
  },
  "recognizer": {
    "model": "models/activity/alz/pressure_activity_model.joblib",
    "state": "var/faces/alz-40109-opc-mock/recognizer_state.json",
    "decision_minutes": 5,
    "start_cut": 423,
    "base_distance_m": 365.03,
    "maintenance_start_hour": 0,
    "maintenance_end_hour": 0,
    "pressure_min": 0.0,
    "pressure_max": 85.0,
    "fill_value": 30.0,
    "threshold": null,
    "min_gap_bins": null,
    "valid_ratio_min": null
  },
  "revision": "sha256:..."
}
```

`PUT` 响应：

```json
{
  "saved": true,
  "file": "alz-40109-opc-mock.toml",
  "backup": "alz-40109-opc-mock.toml.bak",
  "revision": "sha256:...",
  "applied": {
    "opc_restarted": true,
    "connected": true,
    "fields": ["source.url"],
    "error": null,
    "rolled_back": false
  },
  "restart_required": []
}
```

### 8.3 xlsx API

`POST /profiles/xlsx?filename=<safe_name>&target=<id|new>`，原始字节，`application/octet-stream`。
`header_row` 从 1 开始计数（40109 文件为第 2 行）。

响应：

```json
{
  "file": "datas/uploads/new/20261113-100000-40109.xlsx",
  "relative_path": "datas/uploads/new/20261113-100000-40109.xlsx",
  "sheet": "Sheet1",
  "header_row": 2,
  "n_supports": 172,
  "cuts": 422,
  "first_cut": 1,
  "last_cut": 422,
  "last_distance_m": 365.03,
  "suggested": {
    "n_supports": 172,
    "step_m": 0.865,
    "start_cut": 423,
    "base_distance_m": 365.03
  },
  "warnings": []
}
```

### 8.4 检修 API

`POST /opc/maintenance?face=<id>&action=resume|auto`

响应：

```json
{
  "face": "alz-40109-opc-mock",
  "action": "resume",
  "maintenance": {
    "mode": "resume",
    "until": "2026-11-14T08:00:00+08:00",
    "paused": false
  }
}
```

- `resume` 时任务未运行 → 409。
- `auto` 在窗口内 → 立即暂停；不在窗口内 → 保持采集。

### 8.5 OPC 状态

见 §5.5；保留现有字段，新增 `task_running`、`maintenance`、`clock`、`paused_at`。

### 8.6 错误码

| 码 | 场景 |
| --- | --- |
| 400 | 请求体格式错误、上传文件名非法 |
| 404 | profile/face 不存在 |
| 409 | revision 冲突、id 重复、任务未运行、热应用初始化失败 |
| 413 | 上传文件超过 20 MB |
| 422 | 配置校验失败、xlsx 解析失败、state 不兼容 |
| 500 | 文件写入/备份失败、回滚失败 |

### 8.7 系统重启 API

`POST /api/v1/system/restart`

请求：

```json
{"confirm": true, "reason": "profile:alz-40109-opc-mock"}
```

响应：

```json
{"restarting": true, "supervised": true, "exit_code": 75, "boot_id": "old-boot-id"}
```

`/api/v1/healthz` 增加 `boot_id`（进程启动时生成的短 UUID）；前端在重启后等待
`boot_id` 变化，再刷新页面数据。

规则：

- `confirm` 必须为 `true`，否则 422。
- `YYZJ_SUPERVISED != "1"` 或 `app.state.uvicorn_server` 不存在 → 409，
  服务继续运行，不退出；提示用户手动重启 `serve.bat`。
- 已有重启请求时返回 202 + `already=true`，不重复触发。
- 记录客户端 IP、reason 和重启请求时间；不暴露给普通业务接口。
- 测试环境用 `TestClient` 时没有 uvicorn server，返回 409。

### 8.8 P2 可选增强（按建议纳入后续迭代，不阻塞本期）

- `POST /opc/test`：用表单里的 source 配置试连并读一轮，返回耗时/错误，不保存。
- `POST /profiles/{id}/reset-state`：备份并删除识别 state，配合 `start_cut/base_distance`
  重新初始化；需要强确认。
- profile 删除 API + 工作区清理。
- `GET /profiles/{id}/source`：查看源码（只读）。

## 9. 数据流

```text
前端 ProfileDrawer
  ├─ GET /profiles                → 扫描 cfg.profiles_dir + 运行态
  ├─ GET /profiles/{id}           → 解析 profile + runtime 摘要
  ├─ POST /profiles/validate      → 校验 + 影响矩阵
  ├─ POST /profiles/xlsx          → 解析 xlsx，保存到 datas/uploads
  └─ PUT /profiles/{id}
       ├─ 校验 + tomlkit 写文件 + revision/备份
       ├─ blocked 字段 → 拒绝保存
       ├─ restart_required 字段 → 只保存，提示重启
       └─ 热字段 → OpcTasks.restart(face)
            ├─ 停止旧任务（等待 ingest）
            ├─ 原地更新 rt.cfg/registry.cfg
            ├─ 启动新任务 + 初始化握手
            └─ 失败回滚旧配置/旧任务

OPC 循环
  ├─ 读取 OPC 时间（i=2258）→ offset → opc_clock.json
  ├─ 检修窗口判断 → pause/resume
  ├─ CutService.pause_for_maintenance() / resume_after_maintenance()
  └─ 采集 → 识别 → Service.ingest_cut → WebSocket/DB

结构性变更重启：
  前端“立即重启 serve” → POST /system/restart
    → app.state.restart_requested=True
    → uvicorn_server.should_exit=True（延迟 0.5s，先返回 202）
    → lifespan：OpcTasks.stop_all() + registry.close()
    → server.run() 返回 RESTART_EXIT_CODE=75
    → launch.py 等待 2s 重启（最多 5 次）
    → 前端轮询 /healthz，恢复后刷新 faces/opc
```

## 10. 兼容性与迁移

- 现有 profile 文件不需要改结构；`recognizer.maintenance_*` 语义从“只抑制候选刀”扩展为
  “控制 OPC 采集暂停”，但字段名和位置不变。
- `CutService` 默认 `maintenance_enabled=True`，保持现有测试/直接调用行为；
  OPC 面由循环传 `False`，避免双重门控。
- state 文件新增 `maintenance_gap` / `maintenance_paused_at`，旧文件 `setdefault` 补齐。
- `/opc/status`、`/faces` 只加字段，不删旧字段；前端旧字段仍可用。
- 新依赖 `tomlkit`；同步 `pixi.toml`、`requirements.txt` 和部署包说明。
- 新增 profile、修改 `algorithms` 仍需重启 `serve`；`/faces/reload` 保持“提示重启”的行为。
- `serve.bat`/`scripts/launch.py` 增加退出码 75 的守护重启；`trainer.bat`/`sim` 不受影响；
  直接 `python run.py serve` 不自动重启，`/system/restart` 返回 409。
- 不做 DB 迁移；`n_supports` 变更仍要求新工作区/重置工作区。

## 11. 风险与限制

1. **长停采后的识别精度**：恢复后使用检修前的 `bins` 热启动，首刀特征可能偏旧；
   需现场影子运行观察，必要时调整 `maintenance_gap` 行为。
2. **OPC server 时间/时区不一致**：若现场 server 返回本地时间，偏移会显示为时区差；
   UI 会弹出普通偏差或“疑似时区不一致”警告，但不会写入 profile/config.toml，
   由现场确认 OPC server 时区/校时。
3. **热重启并发**：`asyncio.to_thread` 的 ingest 不能被 cancel 终止；必须等待线程完成，
   否则新旧任务可能同时写 state。每面锁 + 协作停止是硬要求。
4. **坏 TOML 导致启动失败**：保存必须“重新解析后再替换”，保留 `.bak`；
   手工编辑仍可能破坏配置，部署前跑 `python run.py check`。
5. **模型与支架数不匹配无法完全校验**：当前识别模型文件没有 supports 元数据；
   UI 只能警告，不能证明 172 台 profile 配 221 台模型一定可用。模型切换只比较
   `feature_names` 和 state 兼容性，一致才允许只重启 OPC；否则回退到重启 `serve`/重建 state。
6. **无鉴权/CSRF**：内网也可能被误操作；写接口至少限制路径、上传大小，
   并在日志中记录客户端 IP；模型路径限制在项目 `models/` 下。
7. **`tag=mock` / `time_step_seconds`**：生产面必须只读/隐藏，避免 `purge_sim` 误删真实数据
   或伪造采集时间。
8. **多 `serve` 进程**：本期按单进程设计；多个进程同时写同一 profile 不受 revision 保护之外
   的协调，部署上应避免。
9. **手动覆盖不持久化**：`serve` 重启后回到 `auto`，这是有意选择；现场需知晓。
10. **serve 自动重启依赖启动方式**：只有 `serve.bat`/`launch.py` 守护下可用；直接
    `python run.py serve` 时 `/system/restart` 返回 409，只能手动重启；最多自动重启 5 次，
    超过后停止，避免坏配置无限重启。
11. **重启期间短暂中断**：HTTP/WebSocket 会断开数秒到数十秒；前端轮询 `/healthz` 并在恢复后
    刷新状态；现场应避免在关键时段频繁保存结构性配置。

## 12. 测试与验收

### 12.1 自动化测试矩阵

| 编号 | 类型 | 场景 | 预期 |
| --- | --- | --- | --- |
| A1 | 单元 | `in_maintenance`：0/0、8/16、22/6、起始/结束边界 | 左闭右开；0/0 不暂停；跨零点正确 |
| A2 | 单元 | OPC `CurrentTime` 为 UTC，部署机 UTC+8 | 检修按本地 8:00–16:00 判断，不整体错 8 小时 |
| A3 | 单元 | OPC 时间 naive/带时区、读取失败 | naive 按 UTC；失败保留缓存并标 `clock.error` |
| A4 | 单元 | 偏移持久化：正常、损坏、URL 变更、超过 24h | 正常加载；损坏忽略；URL 变更失效；超时标 stale |
| A5 | 循环 | 进入窗口、到点恢复 | 连接关闭；暂停期间 connect 调用次数不增加；到点重连 |
| A6 | 循环 | 手动 resume / auto | Event 立即唤醒；resume 能产生候选刀；auto 在窗口内立即暂停 |
| A7 | 循环 | `active` 模式非当前面 | 不启动任务；保存返回 inactive |
| A8 | 单元/前端 | OPC 与本地相差约 8 小时，或相差 2 分钟 | 弹出“疑似时区不一致”/偏差警告；profile/config.toml 不变；不阻断采集 |
| B1 | 识别 | 暂停后 8 小时恢复 | 不补 96 个空 bin；`active` 复位；第一刀可被识别 |
| B2 | 识别 | 暂停时存在 pending 分钟 | pending 被丢弃；恢复后不产生半分钟假刀 |
| B3 | 识别 | 旧 state 无新键 | `setdefault` 后可加载 |
| C1 | 热重启 | 只重启目标面 | 其他面任务不变；目标面新任务运行 |
| C2 | 热重启 | 新模型/state 初始化失败 | 回滚旧配置、旧任务继续；API 409 |
| C3 | 热重启 | 新 URL 连接失败 | 不回滚；返回 connected=false + error |
| C4 | 热重启 | ingest 正在线程中执行 | 等线程完成后再启动新任务；无 state 竞写 |
| C5 | 热重启 | restart_required 字段变更 | 只保存，不停止任务；返回 restart_required |
| C6 | 热重启 | blocked 字段变更（id/n_supports） | 拒绝保存（422），运行时不变 |
| C7 | 热重启 | 切换模型，`feature_names` 一致/不一致 | 一致且 state 兼容→只重启 OPC；不一致→存盘并提示重启 serve/重建 state |
| D1 | profile | 列表含合法/非法/未加载/文件缺失 | 逐文件展示；坏文件不导致 500 |
| D2 | profile | 新建/编辑/id 修改/文件名不一致 | id 不可改；stem 必须等于 id；重复 409 |
| D3 | profile | revision 冲突 | 409 + current_revision；不覆盖 |
| D4 | profile | 写入中断/重新解析失败 | 原文件保留；临时文件清理；返回错误 |
| D5 | profile | 注释/未知键/point_ids | 保存后保留；不丢字段 |
| D6 | profile | state 唯一性/兼容性/DB max_cut | 冲突报错；已有 events 不允许改 start/base |
| D7 | profile | 所有错误/警告规则 | 逐条覆盖；错误阻断，警告提示 |
| E1 | xlsx | 40109 文件 | 172 台、422 刀、365.03 m、step 0.865、start 423 |
| E2 | xlsx | 多 sheet/标题行/单行表头 | 正确找 sheet/表头；不误判 |
| E3 | xlsx | 列数不符/空表/非 xlsx/超大/路径穿越 | 422/413/400；不写非法路径 |
| E4 | xlsx | DB 已有更高刀号 | 建议 start_cut 取 DB max + 1 并警告 |
| F1 | API | `/opc/status` 新字段 | 字段齐全；检修暂停不显示为故障 |
| F2 | API | `/opc/maintenance` 未运行/正常 | 409/200；状态立即更新 |
| F3 | 前端 | 未保存切换/关闭/刷新 | 二次确认；不丢失编辑 |
| F4 | 前端 | 保存后需重启/热应用失败 | banner/toast 明确；刷新 faces/opc |
| F5 | 前端 | OPC 弹层检修/时钟 | 显示本地/OPC/偏差；偏差 >=60s 高亮 |
| F6 | API | `POST /system/restart` 无守护/有守护 | 无守护 409 且服务不退出；有守护 202、`should_exit=True`、返回 75 |
| F7 | 前端 | 重启中轮询 `/healthz` | 断开后自动恢复并刷新 faces/opc；60 秒超时提示 |
| H1 | 启动器 | `serve.bat` + 子进程退出 75 | 2 秒后自动重启；超过 5 次停止；Ctrl+C/关窗杀树 |
| G1 | 验收 | 检修窗口 | `serve.log` 无反复重连；到点自动恢复 |
| G2 | 验收 | 修改 OPC server 时间（连接中） | 偏差和检修判断在刷新周期内更新 |
| G3 | 验收 | 修改 URL/检修小时并保存 | 该面 OPC 自动重启，其他面/服务不重启 |
| G4 | 验收 | 上传 40109 xlsx | 摘要和建议值正确 |
| G5 | 验收 | 新建 profile | 保存提示重启；重启后出现；bootstrap 后可用 |

### 12.2 手工验收

1. 配置 40109 mock 面，检修窗口设为 0/0，启动 `serve`，确认 OPC 正常采集。
2. 把检修窗口改为当前小时起 8 小时，保存并热重启；确认连接关闭、日志不刷重连。
3. 把 OPC server 时间调快/调慢 2 分钟（或使用测试时钟），确认偏差显示和检修判断。
4. 手动恢复采集，确认能继续出刀；恢复自动后在窗口内重新暂停。
5. 修改 URL 为错误地址，保存；确认任务重启、状态显示错误、其他面不受影响。
6. 修改 URL 回正确地址，确认自动重连。
7. 上传 `datas/40109总推进距离矿压数据.xlsx`，确认 172/422/365.03/0.865；
   应用建议并保存，确认 `history_xlsx` 写入。
8. 新建一个 profile，确认保存提示重启；重启后出现在工作面列表；
   执行 bootstrap 后确认能采集/预测。
9. 用 `serve.bat` 启动，点击“立即重启 serve”，确认服务优雅退出并自动重启，
   页面轮询 `/healthz` 后恢复；再用 `python run.py serve` 启动，点击应返回 409 且服务不退出。
10. 打开两个浏览器标签同时编辑同一 profile，确认 revision 冲突提示。
11. 检查 `serve.log` 中检修、时钟、profile 保存/回滚、重启请求日志。

## 13. 实施顺序

1. **共享检修/时钟模块**：`in_maintenance`、`next_start`、偏移计算/持久化；单元测试。
2. **识别内核**：`maintenance_enabled`、`pause_for_maintenance`、`resume_after_maintenance`、
   gap 处理；单元测试。
3. **OPC 循环**：暂停/恢复、时钟读取、手动覆盖 Event、状态字段、日志；循环测试。
4. **OpcTasks.restart**：每面锁、协作停止/等待 ingest、初始化握手、回滚、active 模式、
   模型 `feature_names` 兼容性校验。
5. **profile 服务**：tomlkit 读写、校验、revision、备份、xlsx 解析；测试。
6. **API**：profile、xlsx、maintenance、opc status；FastAPI 路由顺序和错误码。
7. **serve 重启**：`__main__` 退出码、`/system/restart`、`launch.py` 重启循环、`serve.bat`；
   测试无守护/有守护/超次数/Ctrl+C。
8. **前端**：types/api/store、顶栏按钮、ProfileDrawer、OPC 弹层、未保存保护、重启轮询。
9. **文档与验收**：README、示例 profile 注释、手工验收、打包依赖。

## 14. 已确认的决定

1. **时区/时间不一致只告警，不写配置。** 不新增 `[app] timezone`，不把时区/偏差写入
   profile 或 `config.toml`；前端按 §5.2 弹出普通偏差或“疑似时区不一致”警告，
   `opc_clock.json` 仅作为运行缓存。
2. **模型切换优先只重启 OPC。** 新模型可加载、`feature_names` 与当前模型一致且 state
   兼容时，只重启该面 OPC；不满足时保存文件并返回 `restart_required`，由现场重启
   `serve`/重建 state。
3. **P2 可选增强按建议纳入后续迭代。** “测试 OPC 连接”“重置识别 state”、profile 删除、
   源码查看不阻塞本期核心交付。
4. **新建 profile 默认允许复制。** 默认从一个现有 profile 复制结构字段，同时保留
   “空白新建”入口；复制时 state 路径必须重新派生。

其他已确认的实现决策：

- 检修单一事实源在 OPC 循环；OPC 面 `CutService.maintenance_enabled=False`。
- 长停采保留 `bins` 热启动，不补检修空窗，清 `minute_history`，复位 `active/pending`。
- OPC 时间按 UTC 读取，转换到部署机本地时区；不一致只告警，不写配置。
- 手动恢复覆盖到下一次检修开始；`serve` 重启丢失。
- 热应用按 §6.1 矩阵；`id`/`n_supports` 拒绝保存；`restart_required` 字段只保存不热应用。
- TOML 写入用 `tomlkit`，保留注释/未知键；SHA-256 revision 乐观并发。
- 新 profile 必须重启；本期不做删除 UI/API。
- xlsx 上传保存到 `datas/uploads/...`，不覆盖；只返回建议，不直接改运行面。
- 生产面 `tag`/`time_step_seconds` 只读/隐藏。
- serve 重启采用“优雅退出码 75 + `launch.py` 守护重启”；未检测到守护进程时
  `/system/restart` 返回 409，不强杀、不自断服务。不采用进程内重建/`uvicorn --reload`。
