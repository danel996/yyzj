# 配置数据库与工作面运维控制台设计

> 2026-11-13。目标是把工作面配置从 TOML 文件迁移到中心 SQLite，并把
> `reset/bootstrap/trainer/sim` 从命令行搬到浏览器，现场只保留一个 `serve.bat`。
>
> 状态：已实施（2026-11-13）。配置库、工作面列表/路由、配置抽屉、任务队列、
> trainer/mock 子进程、reset 与系统运维页已落地；旧 TOML/旧表/旧 bat 已删除。
>
> 已确认的决策：
> - 只保留一个极小的启动引导（配置数据库路径；其余配置全部进数据库）。
> - 配置库独立于每面业务库，`reset` 不能清掉配置库。
> - **开发阶段不保留旧资产、不做迁移、不做兼容**：旧 TOML、旧 `train_requests`、
>   旧运行数据/模型版本/参数全部删除；首次启动是空库，工作面从 UI 新建。
> - 一期允许“新增/删除工作面后保存，重启 serve 生效”；不要求运行时免重启增删面。
> - 运维操作采用 B 方案：`serve` 作为控制面，`bootstrap/trainer/sim` 由 `serve`
>   启动和停止子进程；`reset` 由 `serve` 停任务后本地执行。

## 0. 结论与范围

本期做三件事：

1. **配置中心**：新增中心 SQLite `config/yyzj.db`，保存全局配置、工作面、OPC、
   识别/检修参数和算法开关；后端提供 CRUD；旧 TOML 删除，不导入。
2. **页面入口**：`/` 工作面列表，`/faces/<id>` 大屏；进入大屏后可返回列表。
3. **运维控制台**：把 `reset`、`bootstrap`、`trainer`、`sim` 搬到 UI，
   提供任务状态、进度、日志、取消和失败重试。

设计上的硬约束：

- **配置库路径不能从配置库自身读取**。`YYZJ_CONFIG_DB` / `--config-db` 是唯一的
  启动引导；默认 `config/yyzj.db`。
- **配置库与业务库分离**。每面业务库仍是 `var/faces/<id>/yyzj.db`，模型/state/
  日志仍放文件系统；配置库只存配置和任务元数据。
- **零工作面也能启动**。首次运行没有数据库、没有工作面时，服务正常启动并显示空列表；
  不能再要求 `default_face` 必须存在。
- **训练不能在 HTTP 请求里同步执行**。长任务必须走任务队列和子进程。
- **`reset` 是破坏性操作**。先停采集/训练/模拟，再删工作区；配置库永远保留。
- **不改变算法、模型文件格式和四面板大屏布局**。只改配置来源、入口和运维方式。

## 1. 目标

1. 现场不再编辑 `config.toml` / `configs/faces/*.toml`，所有配置通过 Web 表单保存。
2. 打开系统先看到工作面列表；每个面可配置 OPC、识别、算法、历史数据。
3. 选择工作面进入现有大屏，大屏可返回列表；URL 可直接访问和刷新。
4. `reset`、`bootstrap`、`trainer`、`sim` 在 UI 内完成，有状态、日志和确认。
5. 首次启动创建空配置库，不扫描、不导入任何旧 TOML；工作面全部从 UI 新建。
6. 配置修改有校验、版本号、冲突检测和明确的“热应用/需重启”提示。

## 2. 非目标

- 不做运行时免重启新增工作面。新增面保存后提示重启 `serve`；删除面会立即停采集并
  从 API 隐藏，但完整清理仍以重启后的状态为准。
- 不做登录、权限、角色；服务仍只部署在内网。
- 不把历史 xlsx、模型权重、刀数据存进配置库；只存路径。
- 不提供任意 shell/脚本执行；只允许白名单内的运维操作。
- 不自动恢复上次中断的训练任务；标记为 `interrupted`，由用户重试。
- 不在 UI 编辑 `serve` 的启动引导（数据库路径）；监听地址/端口可存数据库，
  但修改后需重启。
- **不迁移旧 TOML、旧 `train_requests`、旧 `var/` 运行数据或旧模型版本。**
  开发阶段直接从空库开始；旧文件在实施时删除，不保留导入/回滚路径。
- 不改变 `cuts`、`model_versions`、`predictions`、`settings` 等业务表结构
  （只删除不再使用的 `train_requests` 表）。

## 3. 反目标

- 不做成“通用数据库管理界面”；页面只暴露业务需要的字段。
- 不允许 `reset` 删除配置库或历史源文件。
- 不允许两个训练任务同时操作同一工作面。
- 不允许在页面刷新后丢失任务状态；任务状态必须落库。
- 不允许静默失败：保存、热应用、任务、重启都必须有可见结果。

## 4. 现状与约束

- 配置来源：`config.toml` 提供全局配置；`configs/faces/*.toml` 提供每个工作面的
  `FaceCfg`、`SourceCfg`、`RecognizerCfg`、`algorithms`。
- `yyzj/config.py:load_config()` 在启动时扫描目录并构造 `Config`；`Config.for_face()`
  为每个面深拷贝一份配置，`var_dir` 指向 `var/faces/<id>/`。
- `FaceRegistry` 在 `create_app()` 时一次性创建全部 `FaceRuntime`（`Db/Service`），
  并要求至少有一个默认面；`app.state.svc` 直接指向默认面。
- `OpcTasks` 支持 start/stop/restart/activate；`serve` 的 lifespan 在启动时按
  `opc_mode=all|active` 启动 OPC 任务。
- `reset` 当前是 CLI：默认删除整个 `var/`，`--face` 删除 `var/faces/<id>/`，
  `--all` 删除 `var/faces/`。
- `bootstrap` 当前是 CLI：导入历史宽表并训练/导入初始预测模型；不是切刀识别模型。
- `trainer` 当前是独立进程：轮询 `train_requests`，处理手动训练，并按新增审核数据
  自动训练；启动时会对缺失 active 模型的算法执行 bootstrap。
- `sim` 当前是独立进程 `python run.py sim`，启动 OPC UA mock server；入口是
  `opcua_mock_server.bat`，不是 `sim.bat`。
- 前端是单页大屏，没有 vue-router；`App.vue` 固定渲染 `Dashboard`。
- 现有 `ProfileDrawer` 已支持 TOML 配置编辑，但保存逻辑依赖文件、revision 是
  TOML 的 SHA-256。
- 现有 `POST /system/restart` 通过退出码 75 和 `scripts/launch.py` 实现守护重启；
  本期保留。

## 5. 方案选择

### 5.1 配置存储

| 方案 | 取舍 |
| --- | --- |
| 继续 TOML | 现场仍要编辑文件；多文件一致性差；不满足需求 |
| 每面业务库加配置表 | 配置分散；新增面仍要创建目录/文件；列表聚合麻烦 |
| 中心 SQLite 配置库（选用） | 单文件备份、事务、版本号、CRUD 简单；与现有 SQLite 技术栈一致 |

### 5.2 运维任务执行

| 方案 | 取舍 |
| --- | --- |
| A. serve 内嵌任务线程 | 部署最简单；但训练抢推理资源，serve 崩溃/重启会丢任务，取消困难 |
| B. serve 控制面 + 子进程（选用） | 训练/mock 隔离；复用现有 CLI/core；可停止、可看日志；需处理 Windows 进程生命周期 |
| C. 独立 worker 守护进程 | 任务最稳；但多一个进程和入口，和“现场只留 serve.bat”冲突 |

选 B。`serve` 负责 API、大屏、OPC 采集和进程监督；重任务在子进程中执行。
`reset` 是短操作，由 `serve` 在停止相关任务后同步执行。

### 5.3 训练任务入口

选“训练器统一消费任务队列”：

- `bootstrap` 和手动训练都写入 `jobs` 表；
- `trainer` 子进程轮询 `jobs`，执行训练/自举；
- 自动训练也创建 `jobs` 行，便于 UI 看到历史；
- 这样不会出现 UI 手动训练和 trainer 自动训练同时写同一个面。

## 6. 总体架构

```
浏览器
  ├─ /                 工作面列表
  ├─ /faces/<id>       大屏（现有四面板）
  └─ /system           运维控制台（训练器、任务、全局配置、日志）

FastAPI (serve)
  ├─ ConfigStore ─────────────── config/yyzj.db
  ├─ FaceRegistry ───────────── var/faces/<id>/yyzj.db + Service + OPC task
  ├─ JobManager ─────────────── jobs 表
  ├─ ProcessSupervisor ──────── trainer / mock 子进程
  └─ 现有 /api/v1/*、/ws/realtime

子进程
  ├─ python -m yyzj.trainer daemon --config-db ...
  └─ python -m yyzj.ingest.mock_opcua --config-db ... --face ...
```

默认只有一个用户可见入口 `serve.bat`。CLI 命令保留给开发/应急，但不再是现场主流程。

## 7. 启动引导与配置库

### 7.1 启动引导

只保留以下外部输入：

| 输入 | 默认 | 说明 |
| --- | --- | --- |
| `YYZJ_CONFIG_DB` / `--config-db` | `config/yyzj.db` | 配置库路径；唯一必须外置的配置 |
| `YYZJ_LOG_LEVEL` | `INFO` | 日志级别，沿用现有 |

监听地址、端口、`opc_mode`、路径、算法、审核/训练参数全部存数据库。启动顺序：

1. 解析 `--config-db`；
2. 打开/创建配置库，执行 schema migration；
3. 从数据库构造 `Config`；
4. 读取 `server.host/port` 并启动 uvicorn；
5. 启动 `FaceRegistry`、OPC 任务、JobManager、ProcessSupervisor。

首次运行：创建数据库、写入默认全局配置、创建空工作面列表。**不扫描、不导入任何
旧 TOML**；旧配置在实施阶段删除（§14）。

### 7.2 配置库位置

- 默认：`<项目根>/config/yyzj.db`。
- 不放 `var/`，避免 `reset` 误删。
- 目录不存在时自动创建；`.gitignore` 忽略 `config/*.db`、`*.db.bak-*`、`*.tmp`。
- 启动时启用 WAL、`busy_timeout=30000`、`foreign_keys=ON`。
- schema 版本写 `PRAGMA user_version`；迁移前用 `VACUUM INTO` 备份为
  `config/yyzj.db.bak-YYYYmmdd-HHMMSS`。

## 8. 数据模型

### 8.1 `config_meta`

```sql
CREATE TABLE config_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
-- schema_version, created_at, last_boot_at
```

### 8.2 `global_config`

按 section 存 JSON，便于沿用现有 dataclass 和校验：

```sql
CREATE TABLE global_config (
  section TEXT PRIMARY KEY,     -- app|paths|clean|alerts|algorithm|pb_hgb|review|train|server
  data TEXT NOT NULL,           -- JSON object
  revision INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);
```

- `server.host/port` 也在 `server` section；修改后需重启 `serve`。
- `app.opc_mode`、`paths.var_dir/workspaces_dir`、`algorithm.*`、`review.*`、
  `train.*`、`clean.*`、`pb_hgb.*` 修改后都按“需重启 serve/trainer”处理。
- 运行时仍用现有 dataclass；`ConfigStore` 负责 JSON ↔ dataclass。
- 启动时记录 `boot_config_digest = sha256(所有 section 的规范化 JSON)`；
  API 计算当前 digest，不一致时返回 `restart_required=true`。

### 8.3 `faces`

```sql
CREATE TABLE faces (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  n_supports INTEGER NOT NULL,
  step_m REAL NOT NULL,
  history_xlsx TEXT NOT NULL DEFAULT '',
  algorithms TEXT,                 -- JSON array；NULL=沿用全局 [algorithm]
  source TEXT NOT NULL,            -- JSON object
  recognizer TEXT,                 -- JSON object
  revision INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
```

- `id`、`n_supports` 创建后不可修改；要改只能新建面。
- `revision` 用作乐观并发；每次更新 +1。
- `source`/`recognizer` 用 JSON 存，字段校验复用 `SourceCfg`/`RecognizerCfg`。
- 不把 `counts/status` 存库；运行状态从 `FaceRegistry` 和业务库实时计算。

### 8.4 `jobs`

```sql
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,              -- bootstrap|train
  face_id TEXT NOT NULL,
  algorithm TEXT,
  mode TEXT,                       -- finetune|full
  force INTEGER NOT NULL DEFAULT 0,
  params TEXT,                     -- JSON
  status TEXT NOT NULL,            -- queued|running|cancelling|succeeded|failed|cancelled|interrupted
  progress REAL NOT NULL DEFAULT 0,-- 0..1
  message TEXT,
  log_path TEXT,
  boot_id TEXT,                    -- 开始执行时的 serve 进程 boot_id
  cancel_requested INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT
);
CREATE INDEX ix_jobs_status ON jobs(status, created_at);
CREATE INDEX ix_jobs_face ON jobs(face_id, created_at DESC);
```

- `bootstrap`：一个 job 可包含多个算法；`params` 存 `{"algorithms":[...]}`。
- `train`：`algorithm`、`mode` 必填。
- **同一工作面同时只允许一个 `queued/running/cancelling` 的 `bootstrap|train` 任务**，
  不区分 kind；提交时用事务检查，重复提交返回 409 并给出当前 job id。
- 不迁移旧 `train_requests`。业务库 `SCHEMA` 删除 `train_requests` 表；服务端、
  trainer、前端对它的引用全部删除。开发阶段直接删 `var/` 重建业务库，不保留旧请求。

### 8.5 `processes`

```sql
CREATE TABLE processes (
  kind TEXT NOT NULL,              -- trainer|mock
  face_id TEXT NOT NULL DEFAULT '',
  pid INTEGER,
  status TEXT NOT NULL,            -- starting|running|stopping|stopped|failed
  message TEXT,
  log_path TEXT,
  started_at TEXT,
  heartbeat_at TEXT,
  PRIMARY KEY (kind, face_id)
);
```

- `trainer`：`face_id=''`，全局一个。
- `mock`：每个面一个。
- `serve` 启动时把旧的 `running` 行标记为 `stopped/interrupted`；子进程由
  Windows Job Object / POSIX process group 保证随 `serve` 退出。

### 8.6 `audit_log`

```sql
CREATE TABLE audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  action TEXT NOT NULL,            -- face.create|face.update|face.delete|face.reset|system.reset|...
  face_id TEXT,
  detail TEXT,
  client TEXT
);
```

用于删除、重置、导入、重启等高风险操作留痕；不含敏感信息。

## 9. 配置读写与校验

### 9.1 `ConfigStore`

新增 `yyzj/store/config_store.py`（或 `yyzj/config_store.py`），提供：

- `load_config(bootstrap) -> Config`：读全局 section + faces，构造现有 dataclass；
- `list_faces() -> list[FaceRecord]`；
- `get_face(id)` / `create_face(payload)` / `update_face(id, payload, revision)` /
  `delete_face(id)`；
- `get_global(section)` / `update_global(section, data, revision)`；
- `global_digest()`；
- `jobs` / `processes` / `audit` 的 repository 方法。

约束：

- 每次操作使用短连接（与 `Db` 一致），不要在 async 事件循环里共享连接。
- 写操作包在 `BEGIN IMMEDIATE` 事务里；冲突重试一次后返回 409。
- JSON 使用 `ensure_ascii=False`，键排序后写入，便于 digest 稳定。

### 9.2 校验

复用现有校验逻辑，但数据来源改为数据库：

- `id`：`^[A-Za-z0-9_-]{1,64}$`；已有面不可改。
- `n_supports`：已有面不可改；`source.index_start/end/step` 计算出的数量必须一致。
- `source.type` 只能是 `opcua`；`node_id_mode` 只能是 `string`。
- `source.url` 必须以 `opc.tcp://` 开头。
- `point_ids` 必须覆盖 `points`；缺失时给 warning，用点位中文名兜底。
- `tag` 只能是 `opcua|mock`；非 mock 不允许 `time_step_seconds > 0`。
- `recognizer.decision_minutes` 必须整除 60；`start_cut >= 1`；
  `pressure_min < pressure_max`；`fill_value` 在范围内；检修小时 0–23，
  非 0/0 时起止不能相同。
- `recognizer.state` 在数据库所有面之间必须唯一。
- `model`/`state`/`history_xlsx` 路径：相对项目根解析；禁止 `..` 跳出项目根；
  state 必须位于 `var/faces/<id>/`（新建面默认生成）。
- 识别模型不存在：新面/换模型算 error；已有面未换模型算 warning。
- 历史 xlsx 不存在：warning；首次 bootstrap 前必须上传。
- 已有候选刀时，`start_cut`/`base_distance_m` 不能改。
- `algorithms` 为空时沿用全局；非空时必须是已注册算法。

### 9.3 修订与热应用

- `PUT /faces/{id}` 请求体带 `revision`；SQL `WHERE id=? AND revision=?` 更新。
- 更新成功后：
  - 结构性/需重启字段：保存并返回 `restart_required`，不应用运行时；
  - 可热应用字段：更新数据库后调用 `FaceRegistry.apply_profile()`，必要时
    `OpcTasks.restart(id)`；
  - 热应用初始化失败：运行时回滚到旧 profile，返回 409，数据库保留新值并提示
    “已保存，需重启/修复后重试”。
- `FaceRuntime.revision` 记录运行时版本；列表页用
  `runtime.revision != db.revision` 计算“待应用”。
- 字段矩阵沿用上一版设计：
  - 阻止：`id`、`n_supports`、`source.type`、`source.node_id_mode`、`source.points`；
  - 热应用：`name`（仅显示）、`source.url`/命名空间/超时/模板/范围/point_ids/
    refresh/tag、检修小时、threshold/min_gap/valid_ratio；
  - 需重启：`algorithms`、`step_m`、`recognizer.model`（特征不一致时）、
    `recognizer.state`、`decision_minutes`、`start_cut`、`base_distance_m`、
    `pressure_*`、`fill_value`、`history_xlsx`（下次 bootstrap 使用）。

## 10. 工作面生命周期与 API

### 10.1 启动与零工作面

`create_app` 必须支持没有工作面：

- `FaceRegistry` 构造时允许空；`default` 返回 `None` 或抛 404，不再直接
  `app.state.svc = default_rt.svc`。
- `/api/v1/faces` 返回空列表；`/healthz` 返回 `faces: []`、`model_loaded: false`。
- 需要工作面的接口（`/status`、`/opc/status`、`/cuts` 等）在无 `face` 时返回
  404 “尚未配置工作面”；带未知 `face` 返回 404。
- WebSocket 未知/缺失 `face` 关闭 1008。
- 大屏路由在列表为空时显示引导页，不建立 WebSocket。

### 10.2 工作面列表

`GET /api/v1/faces` 返回数据库与运行态的合并结果：

```json
{
  "id": "alz-40180-opc-prod",
  "name": "ALZ 40180 工作面",
  "n_supports": 221,
  "step_m": 1.0,
  "url": "opc.tcp://...",
  "tag": "opcua",
  "algorithms": ["RF_LSTM", "LightGBM"],
  "revision": 3,
  "loaded": true,
  "running": true,
  "connected": true,
  "maintenance_paused": false,
  "model_ready": true,
  "prediction_ready": {"RF_LSTM": true, "LightGBM": false},
  "history_cuts": 422,
  "last_read_at": "2026-11-13 10:00:00",
  "last_error": null,
  "restart_required": false,
  "sim": {"running": false, "pid": null}
}
```

计算规则：

- `loaded`：当前 `serve` 进程是否有该 `FaceRuntime`。
- `running`：`OpcTasks.is_running(id)`。
- `connected`：`rt.opc_snapshot().connected`。
- `model_ready`：`cfg.path(recognizer.model).is_file()`。
- `prediction_ready`：每个启用算法是否有可用 active 版本（`bundle.available`）。
- `history_cuts`：`rt.db.max_cut(id)`；未加载时返回 `null`。
- `restart_required`：`!loaded` 或 `runtime.revision != db.revision`。

### 10.3 CRUD API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/faces` | 列表（§10.2） |
| `GET` | `/api/v1/faces/{id}` | 详情 + runtime + warnings |
| `POST` | `/api/v1/faces/validate` | 只校验，返回 errors/warnings/impact |
| `POST` | `/api/v1/faces` | 新建；返回 `restart_required: ["profile"]` |
| `PUT` | `/api/v1/faces/{id}` | 修改；带 `revision`；返回热应用结果 |
| `DELETE` | `/api/v1/faces/{id}?confirm=<id>&delete_data=false` | 删除；先停 OPC/sim |
| `POST` | `/api/v1/faces/{id}/activate` | 设为当前面；active 模式启动该面 OPC |
| `POST` | `/api/v1/faces/{id}/history` | 上传 xlsx（原始字节），返回解析建议 |
| `POST` | `/api/v1/faces/{id}/bootstrap` | 提交 bootstrap job |
| `POST` | `/api/v1/faces/{id}/reset` | 清空该面运行数据 |
| `POST` | `/api/v1/faces/{id}/sim` | 启动/停止 mock 数据源 |

不保留 `/api/v1/profiles` 别名、旧字段名或旧响应结构。前端同步改完后直接删除
`profiles` 路由；开发阶段允许破坏性 API 变更。

### 10.4 删除

`DELETE /faces/{id}`：

1. 校验 `confirm == id`；不存在返回 404。
2. 停该面 OPC 任务、sim 进程；若该面存在 `queued/running/cancelling` 的训练 job
   返回 409（带 job id，要求先取消/等待）；不静默丢弃任务。
3. `delete_data=true` 时删除 `var/faces/<id>/`；`false` 时保留数据。
4. 删除数据库行；写 audit。
5. 若该面是当前默认面，切到剩余第一个面；没有剩余则清空默认。
6. 运行时标记删除/移除；API 立即 404。新增面仍需重启 `serve` 才能加载。

### 10.5 重置

`POST /faces/{id}/reset`：

```json
{"confirm": "alz-40180-opc-prod", "delete_logs": false}
```

步骤：

1. 校验 confirm 与面存在。
2. 停该面 OPC；停 sim；该面存在 `queued/running/cancelling` 的 `bootstrap/train`
   job 时返回 409（带 job id），要求先取消/等待。
3. 删除 `var/faces/<id>/`（业务库、模型、识别 state、面日志）。
4. 保留配置行、`history_xlsx` 源文件、`datas/uploads/` 文件。
5. 写 audit；返回 `{"reset": true, "face": id, "deleted": path}`。
6. 列表状态变为“未初始化/需 bootstrap”；不自动重启 OPC。

`POST /system/reset`：

```json
{"confirm": "RESET-ALL", "delete_logs": false}
```

1. 停所有 OPC、sim、trainer。
2. 删除 `var/faces/` 下所有工作区；配置库、`datas/` 保留。
3. trainer 若原本在运行，随后自动重启。
4. 写 audit。

### 10.6 激活与大屏

- `POST /faces/{id}/activate`：设置**进程内**当前面；`opc_mode=active` 时停其他面、
  启动该面；`all` 模式确保该面任务在跑。
- 当前面不写入数据库，避免多浏览器互相覆盖，也不影响全局配置 digest。
- `global_config.app.default_face` 只作为**启动时**的默认面：可为空；为空或无效时
  取排序后的第一个面。启动后由 `activate` 覆盖内存值，不持久化。
- `opc_mode=active` 启动时连接 `app.default_face`（或第一个面）；之后由
  `POST /faces/{id}/activate` 切换。`opc_mode=all` 启动时连接所有面。
- `GET /faces` 的 `default` 字段表示当前内存中的当前面，不代表持久配置。
- 大屏路由使用 `?face=<id>` 的 WebSocket；前端不再依赖服务端默认面。
- 返回列表不停止 OPC；是否停止由 `opc_mode` 决定。

## 11. 任务与进程管理

### 11.1 `JobManager`

新增 `yyzj/server/jobs.py`：

- `submit(kind, face_id, ...)`：校验、去重、写 `jobs`，确保 trainer 在运行。
- `list(filters)` / `get(id)` / `cancel(id)` / `tail_log(id, lines)`。
- 任务状态只由 trainer 更新；`serve` 只在“观察到的进程退出/重启”这一种情况下
  把 `running/cancelling` 任务改为 `interrupted`，避免双写。
- `serve` 启动时把 `boot_id` 不等于当前进程的 `running/cancelling` 任务标记为
  `interrupted`，`queued` 保留。
- trainer 子进程非预期退出或被手动停止时，`ProcessSupervisor` 立即把该 trainer
  正在执行的 job 标记为 `interrupted`（message 写“训练器退出”），并释放该面的
  任务唯一性锁；`queued` 任务保留，trainer 重启后继续执行。
- `interrupted` 任务不自动重试；UI 提供“重试”，重试会创建新 job。
- `POST /system/restart` 会先拒绝新的 job 提交，停止 trainer 并把 running 任务
  标记为 interrupted，再优雅退出；重启后 queued 任务继续执行。
- `bootstrap` 提交时按算法展开：一个 job 的 `params.algorithms` 列表；trainer
  逐算法执行并更新 `progress`。
- 同一面同一时刻只允许一个 `queued/running` 的 `bootstrap|train`；重复提交返回 409
  并给出当前 job id。

### 11.2 训练器

`yyzj/trainer/__main__.py` 增加：

- `--config-db`：指定配置库；从 `ConfigStore` 读取面，不再读 TOML。
- `daemon` 循环改为：
  1. 更新 `processes(trainer, '')` heartbeat；
  2. 查询 `jobs` 中最早的 queued `train|bootstrap`；
  3. 执行并更新 `jobs`/face `events`；
  4. 没有 queued 时，按现有 `due_mode` 自动训练；自动训练也创建 job 行；
  5. sleep `train.poll_seconds`。
- `bootstrap` job：对每个算法调用 `core.bootstrap(cfg, db, force=..., algorithm=...)`；
  某个算法缺数据时记录 skipped，不失败整个 job。
- `train` job：调用 `run_request` 逻辑。
- **trainer 启动时不再自动执行 bootstrap。** 缺失 active 模型的面只在列表/详情显示
  “未初始化”，由用户显式提交 `bootstrap` job；`core.bootstrap()` 保留，现有
  `bootstrap_enabled()` 的启动自举逻辑删除。这样 reset/重启 serve 不会在后台悄悄训练。
- 取消：每个算法/阶段之间检查 `cancel_requested`；运行中的 TensorFlow 拟合不强制中断，
  状态置 `cancelling`，阶段结束后变 `cancelled`。
- 日志：继续写 `var/logs/trainer.log`；每个 job 另写
  `var/logs/jobs/<job_id>.log`，UI 可 tail。
- `processes` heartbeat 超过 3 个 poll 周期未更新，`serve` 标记 trainer `failed`。

### 11.3 `ProcessSupervisor`

新增 `yyzj/server/processes.py`：

- `start(kind, face_id, argv, log_path)`：`subprocess.Popen`，创建日志文件；
  Windows 使用 `CREATE_NEW_PROCESS_GROUP`，POSIX 使用 `start_new_session=True`。
- Windows 使用 Job Object（`KILL_ON_JOB_CLOSE`）确保 `serve` 退出/崩溃时子进程被清理；
  可把 `scripts/launch.py` 里的 Job Object 代码抽到 `yyzj/winproc.py` 复用。
- `stop(kind, face_id, timeout=10)`：先 `terminate()`，超时再 `kill()`；更新 DB。
- `status()`：内存中的 `Popen` 优先，DB 兜底。
- `serve` lifespan 退出时按 `mock → trainer` 顺序停止所有子进程，再关闭 Job Object。
- `trainer` 自动启动：`global_config.train.auto_start_trainer` 默认 `true`；
  启动失败只记录，不阻塞 serve。
- `mock` 不自动重启；`trainer` 非预期退出最多自动重启 3 次（5 分钟窗口），
  超过后标记 `failed`，UI 提示手动启动。
- trainer 退出时由 `ProcessSupervisor` 负责把其 running job 标记为
  `interrupted`；trainer 重启后只消费 `queued`，不自动重跑 interrupted。
- trainer 每轮重新读取 `ConfigStore.list_faces()`；发现某个面被删除时，关闭该面
  的业务库/运行时引用并跳过，不在 `var/faces/<id>/` 下重新创建文件。若仍有该面的
  queued job，标记为 `failed`（message 写“工作面已删除”）。

### 11.4 任务 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/jobs?face=&kind=&status=&limit=` | 任务列表 |
| `GET` | `/api/v1/jobs/{id}` | 任务详情 + 最近日志 |
| `POST` | `/api/v1/jobs/{id}/cancel` | 请求取消 |
| `GET` | `/api/v1/jobs/{id}/log?lines=200` | 日志尾部 |
| `GET` | `/api/v1/trainer` | trainer 状态、pid、heartbeat、队列数 |
| `POST` | `/api/v1/trainer/start` | 启动 trainer |
| `POST` | `/api/v1/trainer/stop` | 停止 trainer |
| `PUT` | `/api/v1/trainer` | 更新自动启动/自动训练开关 |

`GET /faces/{id}/bootstrap` 可返回该面最近 bootstrap job 摘要，便于列表页显示进度。

## 12. `sim`（OPC UA mock）

- 仅 `source.tag == "mock"` 的面允许；生产面返回 422。
- `POST /faces/{id}/sim` body：

```json
{"action": "start", "scenario": "normal", "interval": 1.0, "count": 0, "seed": 42}
```

- 子进程命令：

```
python -m yyzj.ingest.mock_opcua --config-db <path> --face <id> \
  --scenario normal --interval 1.0 --count 0 --seed 42
```

- 端口来自该面 `source.url`；端口被占用返回 409，并提示先停旧进程。
- `action=stop` 停止该面子进程。
- 状态写入 `processes(kind='mock', face_id=id)`；列表页/详情页显示 `sim.running`。
- 生产 UI 默认隐藏 mock 操作；仅在 `tag=mock` 时显示“启动/停止模拟数据源”。
- `serve` 退出时停止所有 mock 进程。

## 13. 前端

### 13.1 路由

新增 `vue-router@4`：

```
/                     FaceListView
/faces/:faceId        DashboardView
/system               SystemView
```

- `App.vue` 改为 `<router-view />`。
- FastAPI 静态托管增加 SPA fallback：非 `/api`、`/ws`、`/docs`、`/openapi.json`
  的 GET 未命中文件时返回 `dist/index.html`，保证 `/faces/<id>` 刷新可用。
- 路由守卫：`/faces/:faceId` 先拉 `/faces`；不存在或未加载时显示错误页/回列表。

### 13.2 工作面列表

`FaceListView`：

- 顶部：标题、刷新、新建工作面、系统运维。
- 卡片/表格列：名称、id、支架数、OPC 地址、算法、状态标签（待重启/未初始化/
  采集中/已连接/检修/错误）、历史刀数、最近采集。
- 操作：进入大屏、配置、初始化/运维、删除。
- 空状态：没有工作面时显示“新建工作面”引导；不提供旧 TOML 导入。
- 5 秒轮询 `/faces`；页面隐藏时暂停。
- 删除/重置使用输入 id 的二次确认；删除可选“同时删除运行数据”。

### 13.3 工作面配置

复用/改造 `ProfileDrawer`：

- 数据源改为 `/faces` API，`revision` 改为整数。
- Tab：基本信息、OPC 连接、识别与检修、历史数据、高级、运维。
- 新建流程：
  1. id/name/n_supports/step_m；
  2. OPC URL/命名空间/模板/范围/point_ids/refresh/tag；
  3. 切刀识别模型路径（默认从模板面复制，n_supports 不一致时警告）；
  4. 算法勾选；
  5. 保存后提示“需重启 serve 生效”，提供“立即重启”。
- 历史数据 Tab：上传 xlsx → 解析摘要 → 应用建议到表单。
- 运维 Tab：状态、bootstrap、reset、模拟数据源（mock）、任务历史、错误日志。
- 保存前校验；`revision` 冲突时提示重新加载，不覆盖。

### 13.4 大屏

- `DashboardView` 读取路由 `faceId`，在 `store.init(faceId)` 前设置
  `api.setActiveFace(faceId)`，再建立 WebSocket。
- 顶栏增加“返回工作面列表”；工作面名称来自路由/列表。
- 移除或弱化原工作面切换器，避免和列表页重复；保留“工作面配置”按钮。
- 路由离开时断开 WebSocket、清理定时器；进入时重连。
- 未加载/模型缺失时显示明确提示，不渲染空图表。

### 13.5 系统运维页

`SystemView`：

- 训练器：状态、pid、心跳、启动/停止、自动启动开关、自动训练开关。
- 任务：按面/类型/状态筛选，进度条、消息、日志查看、取消、重试。
- 全局配置：按 section 展示/编辑；高级参数用 JSON 编辑器 + 后端校验；
  修改后显示“需重启 serve/trainer”。
- 系统操作：重启 serve、清理所有运行数据（强确认）、备份配置库。
- 日志：serve/trainer/最近任务日志尾部；下载。
- 轮询 2 秒；serve 重启时轮询 `/healthz` 的 `boot_id`，恢复后刷新。

### 13.6 API 客户端

- 去掉 axios 全局自动追加 `face` 的拦截器；改为显式 `face` 参数或
  `faceHttp(faceId)`，避免列表/配置/任务接口被误加 `face`。
- 新增 `api/faces.ts`、`api/jobs.ts`、`api/system.ts`。
- 类型：`FaceSummary`、`FaceDetail`、`Job`、`ProcessStatus`、`GlobalConfig`。

## 14. 开发阶段清理（不迁移）

本项目处于开发阶段，**不保留旧配置、旧运行数据、旧模型版本、旧参数、旧任务表**。
实施时一次性清理，首次启动从空配置库开始：

删除清单：

- `config.toml`；
- `configs/faces/` 与 `configs/faces.example/` 下所有 TOML/示例；
- `var/`（业务库 `yyzj.db`、模型版本、识别 state、日志、时钟缓存）；
- 业务库 `SCHEMA` 中的 `train_requests` 表，以及服务端/trainer/前端对它的引用；
- `profiles` API、TOML 读写代码、`tomli`/`tomlkit` 依赖、旧 `--faces-dir` 参数；
- `bootstrap.bat`、`reset.bat`、`trainer.bat`、`opcua_mock_server.bat`
  （现场入口只保留 `serve.bat`；`run.py` CLI 可保留给开发/应急）；
- `var/` 下的旧模型版本/识别 state/业务库；
- `datas/uploads/` 下的旧上传文件；
- `datas/` 的源历史 xlsx 与 `models/activity/` 的当前切刀识别模型是**输入资产**，
  不是旧运行态；保留供新建工作面和测试使用。新面仍必须提供与其支架数匹配的模型。

不提供：

- 旧 TOML 自动导入/手动导入；
- 旧 `train_requests` 迁移；
- `/profiles` 兼容别名、旧响应字段；
- TOML 导出/回滚路径。

首次启动：配置库不存在时创建空库，写入默认全局配置，工作面列表为空；用户在 UI
新建第一个工作面。旧文件不读取、不备份、不回滚。

## 15. 并发与安全

### 15.1 兼容

- 不保留旧 API/旧表/旧文件兼容；前端与后端同版本发布。
- `run.py check` 改为检查配置库 schema、face 数、模型/历史/业务库状态。
- 开发/应急 CLI 仍可读配置库，但不再读 TOML。

### 15.2 并发

- 配置库 WAL + 短事务；`PUT` 带 `revision`；冲突 409。
- 同一面同一时刻一个训练 job；`jobs` 提交用 `BEGIN IMMEDIATE` 检查。
- `reset` 与训练/采集互斥：先停任务，再删目录；删除失败返回 409 并给出占用提示。
- `serve` 单实例假设：启动时对配置库加进程锁（`config/yyzj.lock`）或检查
  `config_meta.last_boot_pid`；第二个 serve 直接拒绝启动，避免双写 OPC/任务。
- 多浏览器同时编辑靠 revision 冲突提示；不做实时协同。

### 15.3 安全

- 仍无登录；仅内网部署，README 明确警告。
- 删除/重置/清理全部要求输入确认词。
- 上传限制 20 MB、仅 `.xlsx`；文件名取 basename。
- 路径限制在项目根内；state 必须落在该面 workspace。
- 运维 API 不允许任意命令/参数；子进程 argv 由后端固定模板生成。
- audit_log 记录高风险操作和客户端 IP。

## 16. 测试

### 16.1 后端单元/接口

- `test_config_store.py`：建库/迁移、CRUD、revision 冲突、全局 digest、零面启动。
- `test_faces_api.py`：列表合并、创建/更新/删除、热应用、需重启字段。
- `test_jobs_api.py`：提交/去重/取消/日志、running 任务重启后变 interrupted。
- `test_trainer_jobs.py`：fake core，验证 bootstrap 多算法进度、train job 状态。
- `test_process_supervisor.py`：dummy 子进程 start/stop/异常退出；Windows Job Object
  行为可单独标记 skip。
- `test_reset.py`：临时 workspace 删除、配置库保留、运行中任务 409。
- `test_system_api.py`：全局配置校验、需重启标记、serve 重启 409/202、导入/导出。

### 16.2 前端

- `npm run build` 必须通过。
- `vue-tsc --noEmit` 通过。
- 手动验收：
  1. 空库启动 → 列表空态 → 新建面 → 提示重启 → 重启后列表显示；
  2. 配置 OPC → 保存 → 状态更新；
  3. 上传 xlsx → bootstrap 任务进度 → 成功后进入大屏；
  4. 返回列表 → 再进入另一个面；
  5. reset → 列表变未初始化 → 重新 bootstrap；
  6. mock 面启动/停止 sim；
  7. 系统页启停 trainer、查看日志、取消任务；
  8. 直接刷新 `/faces/<id>` 不 404。

### 16.3 回归

- 现有 `pytest -q` 全绿；现有维护/时钟/OPC 重启测试不回归。
- `python run.py check` 通过。
- `serve.bat` 退出码 75 重启仍工作；重启后 jobs 状态正确。

## 17. 实施分期

### 一期：配置中心与入口（必须）

1. `ConfigStore` + schema + 零面启动。
2. 清理旧 TOML、`var/`、`train_requests`、旧依赖/API/脚本（§14）。
3. `/faces` CRUD、校验、revision、热应用/需重启。
4. 工作面列表页 + 路由 + 大屏返回列表。
5. 配置抽屉改为 DB。
6. `reset` UI/API（先停任务，保留配置）。
7. `run.py check`、README、打包更新。

### 二期：运维控制台（同一设计，随后落地）

1. `JobManager` + `jobs` 表迁移。
2. trainer 子进程监督、heartbeat、启动/停止/自动重启；删除启动时自动 bootstrap。
3. bootstrap/train UI 与进度、日志、取消。
4. mock 子进程启动/停止。
5. 系统运维页、全局配置编辑、日志查看、导入/导出。

一期完成后现场已可“列表选面 + Web 配置 + 重置”；二期完成“无需命令行训练/模拟”。

## 18. 已定决策与后续可调项

已定：

- 配置库：中心 SQLite `config/yyzj.db`，WAL；每面业务库不变。
- 启动引导：`--config-db` / `YYZJ_CONFIG_DB`；其余进数据库。
- 运维执行：serve 控制面 + 子进程；训练统一走 trainer 队列。
- 新增面：保存后重启 serve 生效；删除面立即停采集并从 API 隐藏。
- `opc_mode` 默认 `all`，保留现有行为；需要省资源可改 `active`。
- TOML/旧数据/旧模型/旧 `train_requests`：全部删除，不迁移、不兼容、不回滚。
- trainer 启动时不自动 bootstrap；只消费显式 `bootstrap` job。
- 无鉴权；内网 + 确认词 + audit_log。

后续可调（不阻塞实施）：

- 是否把 `delete_data` 默认设为 `false`（当前默认 `false`，需显式勾选）。
- 是否在 `serve.bat` 启动后自动打开浏览器（当前只打印 URL）。
- 是否为全局配置做 typed form（一期用 JSON 编辑器，二期可改）。
- 是否增加配置导出定时备份（当前启动迁移备份 + 手动导出）。

## 19. 文档与交付物

- 更新 `README.md`：新启动方式、列表页、配置库、运维页、备份、旧 bat 删除说明。
- 更新 `docs/现场与Mock运行.md`：不再复制 TOML，改为 UI 新建工作面。
- 删除 `configs/faces.example/` 及其中 README；删除 `var/` 和 `datas/uploads/` 旧上传（§14）。
  保留 `datas/` 源历史表和 `models/activity/` 当前输入模型供新面/测试使用。
- `run.py check`：检查配置库、schema 版本、面数量、模型/历史/业务库。
- `serve.bat`：唯一现场入口；打印列表页 URL。
- `.gitignore`：忽略 `config/*.db*`、`config/*.tmp`。
- 打包脚本：包含 `config/` 空目录或首次自动创建；不打包运行时 DB。
