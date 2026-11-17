# 主项目多工作面切换设计

日期：2026-11-11  
状态：已实施（2026-11-12）。本文保留设计决策记录；与当前代码不一致时，以
`README.md` 1.12 节和代码为准。

> 后续决策（2026-11-12）：数据源只保留 **OPC UA**（现场实时或 OPC mock）。
> `SqlPollingSource`、`XlsxPollingSource`、`source.type = "xlsx"/"sql"` 均已移除；
> 本文中涉及 xlsx/SQL 源的段落仅作历史设计记录，不代表当前实现。
> `history_xlsx` 仍保留，但只用于 bootstrap 和 OPC mock 的 `replay`。
>
> 同日增补：`serve` 支持 `[app] opc_mode = "all" | "active"`。`all` 同时连接所有
> 工作面；`active` 只连接当前面，前端切换时通过 `POST /api/v1/faces/activate`
> 停止旧 OPC 任务、启动新任务。
>
> 迁移工具已移除（2026-11-12）：开发阶段没有旧的现场部署，`migrate-faces.bat` /
> `run.py migrate-faces` 不提供；6.8 节仅作历史设计记录。
范围：`yyzj/` 服务端、训练器、模拟器、`web/` 前端  
不涉及：算法模型结构、预测公式、外部转换程序

## 1. 目标

主项目当前以 40109 工作面的历史数据训练和演示，但现场是另一个工作面、另一套数据，仍使用同一组算法和大屏界面。本次要实现：

> 同一个 `serve` 进程同时管理多个工作面；前端增加工作面选择器，切换后所有面板、审核、历史、模型、设置都切换到该工作面；现有页面布局和四个面板形式保持不变。

成功标准：

1. 前端可以在两个及以上工作面之间切换，切换后首屏快照、实测/预测曲线、3D 曲面、审核、历史、模型、设置都来自所选工作面；
2. 一个工作面的审核、设置、模型版本、训练请求、告警不会影响另一个工作面；
3. 不同工作面可以使用不同的支架数、推进距离、历史表和 OPC 源表；
4. 现有 40109 单工作面配置和测试保持兼容；
5. 训练器可以按工作面分别训练，服务进程切换工作面时不需要重启。

## 2. 非目标

- 不改变 RF_LSTM / LightGBM / PINN / PB_HGB 的算法实现、特征、模型文件格式；
- 不改变大屏布局、四个面板的视觉形式、审核/历史/设置抽屉结构；
- 不做跨工作面的汇总统计、对比大屏；
- 不做用户登录与工作面级权限；
- 不把训练放进服务进程，训练仍由 trainer 独立进程完成；
- 不为外部参考程序增加新功能，外部参考实现只作为转换规则参考。

## 3. 现状

- `cuts`、`model_versions`、`predictions` 表已有 `face_id`，数据库层面部分支持多工作面；
- `settings`、`train_requests`、`events` 没有 `face_id`，目前是全局的；
- `var/yyzj.db`、`var/models/`、`var/logs/` 是全局共用的；
- `config.toml` 只有一个 `[face]` 和一个 `[source]`；
- `serve` 启动时创建一个 `Db`、一个 `Service`、一个 `Hub`；
- `trainer` 启动时只处理一个 `Config.face.id`；
- 前端请求不携带工作面参数，WebSocket 只有一个 `/ws/realtime`；
- 前端顶栏不显示工作面编号，页面本身不依赖具体工作面。

## 4. 可选方案与选择

### 方案 A：单库多工作面，所有表加 `face_id`

- 一个 `var/yyzj.db`、一个 `var/models/`；
- 给 `settings`、`train_requests`、`events` 增加 `face_id` 并迁移旧库；
- 服务端按 `face_id` 过滤所有查询；
- 模型版本仍全局编号，清理和训练需要额外处理工作面维度。

优点：单库集中管理。  
缺点：改表、迁移旧库、设置/事件/训练请求全部要改查询；模型版本和清理容易串面。

### 方案 B：每个工作面独立工作区（已选）

```text
var/faces/<face_id>/
  yyzj.db
  models/
  recognizer_state.json
var/logs/                    # serve.log / trainer.log，行内带 face=<id>
```

- 每个工作面使用独立的 `Config` 副本、`Db`、`Service`、模型目录、日志；
- `settings`、`events`、`train_requests`、版本号天然按工作面隔离，不需要改这些表的结构；
- 不同工作面可以使用不同的 `n_supports`、`step_m`、`history_xlsx`、`source`；
- 旧 40109 的 `var/` 迁移到 `var/faces/40109/`；
- 前端只增加工作面选择器，页面形式不变。

优点：隔离彻底、改动集中、旧代码复用率高、单个工作面可独立备份/重置。  
缺点：同一进程维护多个 `Db`/`Service`，模型内存占用随工作面数增加。

### 方案 C：一个工作面一个进程/端口

- 每个工作面启动一个 `serve`，前端切换时切换后端地址。

优点：后端改动最小。  
缺点：前端/运维要维护多个端口和进程，WebSocket 地址也要跟着换，不是单进程多工作面。

**结论：采用方案 B。**

## 5. 配置结构

多工作面不再把所有面写进 `config.toml` 的固定 `[faces.<id>]` 段，而是：

- `config.toml` 只保留全局配置和**工作面 profile 目录**；
- 每个工作面一个独立的 **TOML profile** 文件，代码扫描目录动态加载；
- profile 只使用 TOML（`.toml`），字段与全局配置一样可写详细注释；
- 新增工作面 = 新增一个 `.toml` 文件，不需要改代码、不需要改 `config.toml`；
- 删除工作面 = 删除 `.toml` 文件；
- 同一目录下同一个 `id` 出现两次直接报错，避免静默覆盖；
- 支持启动参数/环境变量指定 profile 目录，便于现场用不同配置包；
- profile 文件内必须写清楚每个字段的用途、单位、是否必填，便于现场交接。

### 5.1 全局 `config.toml`

```toml
[app]
default_face = "alz-40180-opc-prod"             # 可选；不写则取扫描到的第一个面
faces_dir = "configs/faces"      # 工作面 profile 目录，可用 --faces-dir / YYZJ_FACES_DIR 覆盖

[paths]
var_dir = "var"                  # 全局运行目录
workspaces_dir = "var/faces"     # 每个面的 DB/模型/日志等工作区

[algorithm]
# 全局默认算法集合；工作面 profile 可用 algorithms = [...] 覆盖
RF_LSTM = true
LightGBM = true
PINN = false
PB_HGB = true

# [server] / [train] / [review] / [clean] / [alerts] / [pb_hgb] 保持全局
```

### 5.2 工作面 profile：`configs/faces/alz-40180-opc-prod.toml`

```toml
# =============================================================================
# 工作面 profile：一个文件 = 一个工作面
# 新增工作面：复制本文件为 configs/faces/<新id>.toml，改参数即可；不改 Python。
# 删除工作面：删除本文件。不要把多个工作面写进同一个文件。
# =============================================================================

# 工作面唯一标识：只用于 URL/WS/目录名，不是支架数。
# 只能是 ASCII 字母、数字、下划线、短横线，建议 1~32 字符，例如 alz-40180-opc-prod、face_b。
id = "alz-40180-opc-prod"

# 界面显示名称，可用中文；只用于展示，不参与接口路径。
name = "ALZ 工作面"

# 支架数量：必须与现场实际支架列数、该面识别模型训练时的支架数一致。
# 与 id 无关；换支架数必须换模型/新建工作区。
n_supports = 221

# 每刀名义推进距离（米/刀）。用于由候选刀序号推算推进距离，不参与切刀识别。
step_m = 1.0

# 历史数据标准逐刀表（相对 config.toml 所在目录）。
# 列：相对刀数 | 推进距离/m | 进刀时间 | 1# ... n_supports#
history_xlsx = "datas/alz标准逐刀表.xlsx"

# 本面启用的预测算法；不写则沿用全局 [algorithm]。
# PINN 只有提供该面匹配的预训练包时才加入。
algorithms = ["RF_LSTM", "LightGBM", "PB_HGB"]

# =============================================================================
# 数据源：opcua / xlsx
# 现场实时接入和本地演示统一用 opcua；回放/过渡用 xlsx。
# 不再支持 sql；演示数据由 OPC UA mock 服务器提供。
# =============================================================================
[source]
# 数据源类型：
#   opcua = 主项目内置 OPC UA 采集，实时进入前端/数据库/训练数据（现场主路径、mock 演示）
#   xlsx  = 轮询标准逐刀表文件（回放、人工核对、过渡）
type = "opcua"

# ---- type = "opcua" 时必填 ----
# OPC UA 服务端地址。
url = "opc.tcp://192.168.54.22:60020"

# 自定义命名空间索引；现场为 2（UaExpert 的 NS2）。
namespace_index = 2

# NodeId 模式：现场为 "string"；是否按字符串模板拼接 NodeId。
node_id_mode = "string"

# 字符串 NodeId 模板；{namespace}/{index}/{point_id} 会被替换。
node_id_template = "ns={namespace};s=shields/{index}/sensor/{point_id}"

# 支架编号范围（含首尾）；index_end - index_start + 1 必须等于 n_supports。
index_start = 1
index_end = 221
index_step = 1

# 每个支架要采集的点位中文名；顺序决定 CSV/DataFrame 的列顺序。
points = ["左前立柱压力", "右前立柱压力"]

# 服务端刷新/采集周期（秒）；现场为 60。
refresh_seconds = 60

# 每刀推进距离（米/刀）；与顶层 step_m 保持一致，供识别内核使用。
advance_per_cut_m = 1.0

# 数据来源标记，写入数据库 cuts.source；现场建议 "opcua"。
tag = "opcua"

# 点位中文名 -> NodeId 后缀；只有 node_id_template 含 {point_id} 时需要。
[source.point_ids]
"左前立柱压力" = "left_pressure1"
"右前立柱压力" = "right_pressure1"

# =============================================================================
# 内置切刀识别内核
# 仅 source.type = "opcua" 时需要；其他数据源已有逐刀表，不需要识别。
# =============================================================================
[recognizer]
# 该面的活动识别模型；必须按该面支架数训练。
model = "models/activity/alz/pressure_activity_model.joblib"

# 识别进度/跨批次状态文件；运行中不能删除，不同工作面不要共用。
state = "var/faces/alz-40180-opc-prod/recognizer_state.json"

# 判断周期（分钟）；必须与模型训练周期一致，默认 5。
decision_minutes = 5

# 第一条输出候选刀的相对刀号；接已有标准表时用于偏移。
start_cut = 1

# 第一条输出刀之前的累计推进距离（米）；首刀距离 = base_distance_m + step_m。
base_distance_m = 0.0

# 检修时段（小时，左闭右开）；默认 08:00~16:00 不新增候选刀。
maintenance_start_hour = 8
maintenance_end_hour = 16
```

### 5.3 另一个工作面：`configs/faces/face_b.toml`

```toml
id = "face_b"
name = "B 工作面"
n_supports = 180                 # 支架数可以完全不同
step_m = 1.2
history_xlsx = "datas/face_b标准逐刀表.xlsx"
algorithms = ["RF_LSTM", "LightGBM", "PB_HGB"]

[source]
type = "xlsx"                    # 回放/过渡路径
path = "runtime/face_b/左前立柱_候选逐刀压力.xlsx"
sheet = "左前立柱逐刀压力"
poll_seconds = 5.0
tag = "xlsx"
```

profile 只使用 TOML。新增工作面等价于新增 `configs/faces/<id>.toml`，不需要改代码或全局 `config.toml`；profile 内每个字段都应有中文注释，说明单位、必填性和变更影响。

约定：

- `[algorithm]`、`[train]`、`[review]`、`[clean]`、`[alerts]`、`[server]`、`[pb_hgb]` 保持全局；运行时的阈值、审核模式、算法勾选仍写入各工作面的 `settings`。
- 每个工作面的 `var_dir` 自动设为 `workspaces_dir/<face_id>`，不需要手工配置；
- `db_path`、`models_dir`、日志目录都由该工作面工作区派生；
- profile 的 `history_xlsx`、`source.path`（xlsx 源）相对 `config.toml` 所在目录解析；
- 工作面 id 作为 URL/WS 参数，必须是稳定、短、不含路径分隔符的 ASCII 标识（如 `alz-40180-opc-prod`、`face_b`）；**id 与支架数无关**，不能把 `221` 当作 id 使用；
- 支架数放在 `n_supports`，可以是任意正整数；同一 id 的支架数改变意味着数据/模型不兼容，应换新 id 或重建工作区；
- 显示名称放在 `name`，可用中文；API/WS 只使用 id；
- profile 文件按文件名排序加载，`id` 必须全局唯一；`default_face` 必须命中某个 profile；
- 新增/删除工作面只增删 `configs/faces/*.toml`，不需要修改代码或 `config.toml`。

### 5.4 每个工作面的数据契约

历史数据和实时数据分开：

- **历史数据**：该工作面的一份标准逐刀 `.xlsx`（`history_xlsx`），列固定为
  `相对刀数 | 推进距离/m | 进刀时间 | 1# | 2# | … | N#`。
  允许首行是标题行、第二行才是列名（兼容 40109 历史表），也允许只有一行列名（兼容 Excel 转换程序输出）。
  `data.load_history` 改为按列名识别表头，不再固定跳过前两行。
- **实时数据（现场主路径）**：`source.type = "opcua"`。主项目内置 OPC UA 采集与切刀识别：
  OPC UA → 每 60 秒快照 → 内置 `CutService` 识别候选刀 → 直接调用 `Service.ingest_cut` 入该面数据库
  → 前端 WebSocket 收到读数/预测/评分 → trainer 从同一数据库读取审核通过数据训练预测模型。
  实时链路不依赖 xlsx 文件落盘。
- **标准 xlsx（审计/回放/兼容路径）**：`source.type = "xlsx"` 仍保留。外部转换程序按规则生成标准逐刀表时，
  主项目用 `XlsxPollingSource` 轮询；该路径用于回放、人工核对、或现场暂时不内置 OPC 采集的过渡阶段。
- **压力列**：识别内核默认使用**左前立柱压力**；右前立柱压力同步采集/保存，但当前模型训练使用单侧。
- **写入方式**：实时路径直接写数据库；若启用 xlsx 审计输出，适配层必须用“临时文件 + 原子替换”，
  主项目读取失败时记录日志并在下一轮重试，不清空已有数据。
- **工作面历史/实时数据**的支架数必须等于该面 `n_supports`，否则启动/入刀时明确报错。

### 5.5 工作面级算法启用

- 全局 `[algorithm]` 仍作为默认；
- profile 的 `algorithms = [...]` 可覆盖该面的启用集合；
- 新工作面默认只启用 `RF_LSTM`、`LightGBM`、`PB_HGB` 三个可重训算法；
- `PINN` 只有在该面提供匹配的预训练交付包时才启用；
- `bootstrap --all` 遇到没有 PINN 包的面时记录“跳过 PINN”并继续，不把整个 bootstrap 判为失败；
- `/status.algorithms` 继续列出未加载算法及原因，前端算法勾选只显示该面实际启用的集合。

## 6. 核心改动

### 6.1 配置层 (`yyzj/config.py`)

新增：

- `FaceProfile`：保存 `face: FaceCfg`（含 `id`、`name`、`n_supports`）、`source: SourceCfg`、`recognizer: RecognizerCfg | None`、`algorithms: list[str] | None`、可选的工作面级覆盖；
- `RecognizerCfg`：切刀识别内核配置（模型、state、判断周期、起始刀号/距离、检修窗口、预处理口径）；仅 `source.type = "opcua"` 时需要；预热窗口是内核内部参数，不暴露到 profile；
- `Config.faces: dict[str, FaceProfile]`：由 profile 目录扫描结果动态填充；
- `Config.app.default_face` / `Config.app.faces_dir`：默认工作面与 profile 目录（默认 `configs/faces`）；
- `Config.workspaces_dir`：运行数据目录（默认 `var/faces`）；
- `Config.face_ids`：动态列表；
- `Config.for_face(face_id) -> Config`：返回该工作面的 `Config` 副本，替换 `face`、`source`、`recognizer`，按 `algorithms` 覆盖算法开关，并把 `paths.var_dir` 指向 `workspaces_dir/<face_id>`；
- `SourceCfg.type`：最终只保留 `opcua`（内置 `OpcUaReader`）；`xlsx`/`sql` 源已移除。

`load_config()`：

- profile 目录来源优先级：`--faces-dir` > 环境变量 `YYZJ_FACES_DIR` > `config.toml [app].faces_dir` > 默认 `configs/faces`；
- 扫描目录下所有 `*.toml`，逐个解析 `id/name/n_supports/step_m/history_xlsx/algorithms/[source]/[recognizer]`；
- 使用 `tomllib`（Python 3.11+）或 `tomli`（Python 3.10）；解析后归一化为 `FaceProfile`；
- 没有 profile 目录/文件时，服务启动直接报错并提示从 `configs/faces.example/` 复制；不再回退旧 `[face]`/`[source]`；
- `default_face` 必须命中某个 profile；未配置时取排序后的第一个；
- face id 校验：`^[A-Za-z0-9_-]{1,64}$`，重复 id 报错；`name` 可为中文；`n_supports` 只要求正数，与 id 无关；
- `overrides`（测试用）仍可覆盖全局配置和单工作面配置。

新增 `POST /api/v1/faces/reload`（可选首版功能）：重新扫描 profile 目录，新增/移除/修改工作面；移除面时停止其采集/轮询任务并关闭连接。若不实现热重载，新增 profile 后重启 `serve` 即可，仍不需要改代码或 `config.toml`。

### 6.2 服务层 (`yyzj/server/`)

新增 `FaceRegistry`：

- 持有全局 `Config`；
- 启动时为所有工作面创建并缓存 `FaceRuntime`：`Config`、`Db`、`Service`、`source`；
- 工作面数量预期为 2–5 个，先采用简单实现，后续需要再改为按需加载；
- 每个工作面启动自己的后台任务：
  - `poll_events`（2 s）
  - `poll_source`（该面 `source.poll_seconds`，无 source 则不启动）
- 全局只保留一个 `monitor_loop`（事件循环阻塞监控）和一个 `pinger`。

`Service` 本身保持单工作面语义，只接收该工作面的 `Config` 和 `Db`；这样现有业务逻辑（质检、评分、预测、审核）几乎不变。

新增 `XlsxPollingSource`（`yyzj/ingest/sources.py`，兼容/回放路径）：

- 轮询 profile 的 `[source]` 指定的标准逐刀 xlsx；
- 按列名读取 `相对刀数 / 推进距离/m / 进刀时间 / 1#…N#`；
- 只返回 `相对刀数 > 本地最大刀号` 的行，按刀号升序；
- 文件被原子替换时重新读取；读取失败记录日志并在下一轮重试；
- 校验支架列数等于该面 `n_supports`，不匹配时报错并暂停该面入刀；
- `data.load_history` 同步改为按列名识别表头，兼容“标题行 + 列名行”和“只有列名行”两种 xlsx。

新增 `OpcUaCutSource`（现场主路径）：

- 代码从外部参考实现提取到主项目，不跨路径 import；
- 位置建议：`yyzj/ingest/opcua/`（OPC 客户端/节点映射）、`yyzj/ingest/recognizer/`（CutService/特征/模型）、`models/activity/221/`（221 台活动识别模型）；
- 每个 OPC 面一个异步采集任务：连接/重连 OPC UA，每 `refresh_seconds` 读取 221×2 点位；
- 把一轮数据构造成 Excel 内核要求的 DataFrame（`采集时间/轮次/支架编号/左前/右前/异常`）；
- 在线程中调用 `CutService.ingest()`，取出新增候选刀事件；
- 对每个新事件构造 `cut` dict，调用 `Service.ingest_cut`，复用质检、评分、预测、WebSocket 推送和入库；
- `CutService` 的模型/阈值/预热/检修窗口按该面 profile 的 `[recognizer]` 配置；
- 可选地把标准逐刀表导出到该面工作区，供审计/回放；导出不是前端/训练的必经路径；
- OPC 断线时保持重连，不阻塞其他工作面；重复/迟到数据由 `Xlsx`/刀号去重和 `Service.ingest_cut` 的 `INSERT OR IGNORE` 兜底。

依赖：主项目新增 `asyncua`（OPC UA 客户端）和 `scipy/joblib`（识别内核已依赖）；`pixi.toml`、`requirements.txt`、现场包需同步。

### 6.3 Hub / WebSocket

`Hub` 增加工作面维度：

- 客户端注册时记录 `face_id`；
- `publish(face_id, type, data)` 只发给订阅该工作面的客户端；
- 每个客户端仍保持有界队列，慢客户端只丢自己的消息；
- WebSocket 地址改为 `/ws/realtime?face=<id>`；
- 连接时校验工作面存在，发送该工作面的快照；切换工作面由前端断开旧连接、建立新连接。

### 6.4 HTTP API

新增：

- `GET /api/v1/faces`：返回 `[{id, name, n_supports, default}]`，供前端选择器使用。

所有业务接口增加可选 `face` 参数：

- `GET /status?face=`
- `GET /surface?face=`
- `GET /cuts?face=`
- `GET /cuts/latest?face=`
- `GET /history/*?face=`
- `GET /review/*?face=`
- `POST /review/*?face=`
- `GET/PUT /settings?face=`
- `GET /models?face=`
- `POST /models/{version}/activate?face=`
- `GET /train/requests?face=`
- `POST /train?face=`
- `POST /predict?face=`

未传 `face` 时使用 `default_face`，保持旧前端/脚本兼容。

### 6.5 训练器 (`yyzj/trainer/`)

- `trainer daemon` 加载所有工作面，按工作面依次执行：
  - 检查/补 bootstrap；
  - 处理该面的手动训练请求；
  - 按 `due_mode` 判断自动训练；
  - 心跳日志带工作面前缀。
- `trainer bootstrap --face <id>`、`trainer once --face <id>` 指定工作面；
- 不指定 `--face` 时使用 `default_face`；`--all` 可用于 bootstrap/once 遍历所有面；
- `bootstrap` 每次只训练一个算法，需配合 `--algorithm` 对多算法 profile 逐个执行；PINN 缺少匹配交付包时记录“跳过 PINN”，其他算法继续；
- 训练仍是一个进程串行处理，某个面训练时间长会延后其他面的训练；这是首版可接受的限制，后续可拆成每面一个 trainer 进程。

### 6.6 OPC UA mock 服务器（替代 SQL 模拟器）

新 profile 不再使用 `source.type = "sql"`，演示/开发不再写 `var/sim_remote.db`，改用 OPC UA mock 服务器：

- 新模块 `yyzj/ingest/mock_opcua.py`，基于 `asyncua.Server`；
- 暴露与现场一致的字符串 NodeId：`ns=2;s=shields/{index}/sensor/{point_id}`；
- 使用内置 `MockGenerator` 生成合成压力；`--scenario replay` 读取 profile 的 `history_xlsx` 逐刀快照回放；
- 按 profile 的支架数 `n_supports`、点位、刷新周期生成数据；支持 221、172 或任意正数；
- 每个周期把新值写入 OPC UA 节点，主项目 `OpcUaReader` 像连现场一样采集；
- `run.py sim --face <id>` / `opcua_mock_server.bat --face <id>` 启动该面的 mock 服务器；默认监听 `opc.tcp://127.0.0.1:<port>`；
- 演示用 profile 的 `source.url` 指向 mock 地址；现场 profile 指向真实 OPC UA；
- 支持 `--interval` 覆盖刷新周期（测试可设 1–5 秒），生产默认 60 秒；
- 旧单面 SQL 兼容、`SqlPollingSource`、`sim_remote.db` 和 SQLAlchemy 依赖均已移除；
- mock 数据在 `cuts.source` 中标记为 `mock`，`purge_sim`/`reset --face` 可清理；现场数据标记为 `opcua`。

### 6.7 前端 (`web/src/`)

- `api/index.ts` 增加模块级 `activeFace` 和 `setActiveFace()`；
- axios 请求拦截器统一给 `/api/v1` 请求追加 `face` 参数，组件不需要逐个改 API 调用；
- 新增 `fetchFaces()`；
- `store/modules/screen.ts` 增加：
  - `faces`、`faceId`；
  - `loadFaces()`；
  - `setFace(id)`：设置当前面、清空 `reading`/`prediction`/`alerts`/`surface`/`surfaceCache`/`model`/`liveMae`/`pending` 等状态，断开并按新 face 重连，重新加载曲面；
- `WS_URL` 改为函数或在连接时拼接 `?face=...`；
- `ScreenHeader.vue` 在状态栏加入工作面选择器（`el-select`），布局与现有按钮一致；不改变页面结构；
- `Snapshot.face_id` 用于确认当前连接的面；
- 审核/历史/模型抽屉通过 axios 拦截器自动跟随当前面；切换面时递增 `reviewTick`/`modelTick`，打开中的抽屉重新拉取。

### 6.8 数据迁移（历史设计，已移除）

> 开发阶段没有旧现场部署，本节命令与批处理未实现/已删除；旧 `var/` 直接 `reset.bat`。

旧单工作面部署：

```text
var/yyzj.db
var/models/
var/logs/            # serve.log / trainer.log
```

多工作面下：`serve` 和 `trainer` 当前都写全局 `var/logs/`（每行带 `face=<id>`）；
每个面工作区里的 `logs/` 目录预留给后续按面拆分进程时使用，目前不作为主日志路径。

迁移到旧 `[face].id` 对应的工作区（不是 `default_face`）：

```text
var/faces/<旧 [face].id>/
  yyzj.db
  models/
  logs/
```

提供一次性命令：

```bat
python run.py migrate-faces
```

行为：

- 目标以旧 `[face].id` 为准，避免把 40109 的历史数据迁到新面；
- 若目标工作区已存在，提示已迁移，不覆盖；
- 若旧库中同时存在多个 `face_id`，拒绝自动迁移并提示人工拆分；
- 否则复制（默认保留旧文件，不删除）数据库、模型目录、日志；
- 迁移后建议人工核对 `config.toml` 的 `[app] default_face` 和 `configs/faces/<旧face>.toml`；
- 未配置 `[faces]` 的旧部署不触发迁移，继续使用旧 `var/`。

### 6.9 运行入口与批处理

- `run.py` 新增/调整：
  - 全局参数/环境变量 `--faces-dir`（`YYZJ_FACES_DIR`）指定工作面 profile 目录；
  - `migrate-faces`；
  - `serve` 增加 `--face`（仅指定启动时默认面，运行时仍可切换）；
  - `bootstrap`/`trainer once`/`trainer bootstrap` 增加 `--face`、`--all`；
  - `sim` 改为启动 OPC UA mock 服务器；新增 `opcua-mock` 别名；
  - `reset` 增加 `--face <id>`、`--all`，默认仍删除整个 `var/`；
  - `check` 打印工作面列表及各面工作区是否存在。
- `serve.bat`、`trainer.bat`、`bootstrap.bat`、`opcua_mock_server.bat` 继续透传参数，不新增批处理文件。

### 6.10 外部代码提取与内置 OPC 采集

外部参考实现和主项目目前不在同一路径。生产运行不能依赖跨目录相对 import，需要把所需代码提取进主项目：

```text
yyzj/ingest/opcua/
  client.py          # 从外部参考实现提取：配置、Target、NodeId、批量读、重连
  loop.py            # 每个 OPC 面的异步采集 → 识别 → Service.ingest_cut
yyzj/ingest/recognizer/
  service.py         # 内置 CutService
  pressure_features.py
  spatial_features.py
models/activity/alz/pressure_activity_model.joblib
```

提取原则：

- 只提取运行必需的采集、识别、特征和模型代码，不搬运 CLI、bat、Excel 输入输出批处理；
- 保留原外部参考实现；生产以主项目内副本为准；
- `CutService` 的 `read_data()`/CLI 不参与生产链路，生产直接调用 `ingest(DataFrame)`；
- 为识别内核增加 `take_new_events()`（或等价方法），只返回上次消费之后的新候选刀；
- 每个 OPC 面独立配置、`state.json`、模型和可选 xlsx 审计输出；
- 现场数据未到位前，用历史采集 CSV 做回放测试，不调阈值、不改判定规则；
- 现场数据到位后做影子运行，核对候选刀与人工计刀，必要时重训 221 台活动识别模型。

运行时序：

1. OPC 每 60 秒读取 221×2 点位；
2. 转 DataFrame，调用 `CutService.ingest()`；
3. 取出新增候选刀事件，调用 `Service.ingest_cut` 入该面数据库；
4. 该调用立即产生 `reading` / `prediction` / `evaluation` 推送，前端更新；
5. trainer 从同一数据库读取审核通过/自动放行的刀，按 `due_mode` 训练预测模型；
6. 新模型上线后写 `model_updated` 事件，服务热加载，前端收到 `model_updated` / `algorithms_updated`。

注意：`CutService` 的 ExtraTrees 是“切刀识别模型”，与主项目的 RF_LSTM/LightGBM/PINN/PB_HGB 预测模型是两套模型。OPC 数据更新的是切刀识别结果和预测模型训练数据；切刀识别模型本身不会由主训练器自动重训，需单独维护。

## 7. 数据流

```text
前端选择工作面 face=alz-40180-opc-prod
        │
        ├─ HTTP /api/v1/status?face=alz-40180-opc-prod ──► FaceRegistry.get("alz-40180-opc-prod").svc
        │
        └─ WS /ws/realtime?face=alz-40180-opc-prod ─────► Hub 订阅 alz-40180-opc-prod
                                                   ▲
每个工作面后台任务：                                │
  poll_events(alz-40180-opc-prod) → 热加载/预测 → Hub.publish("alz-40180-opc-prod", ...)
                                                   ▲
  OPC 采集(alz-40180-opc-prod) → CutService.ingest → Service.ingest_cut ─┘
        │
        └─ 可选：导出标准逐刀 xlsx，供审计/回放

poll_source 按该面 source.type：
  opcua → OpcUaCutSource     → OPC UA 实时采集 + 切刀识别（现场主路径、mock 演示）
  xlsx  → XlsxPollingSource  → 标准逐刀表（回放/过渡）
```

工作面之间共享：

- 算法代码、全局训练参数、服务端口、前端页面；
- 不共享数据库、模型目录、设置、事件、训练请求、告警、状态文件。

## 8. 兼容性

- 没有 `[faces]` 的旧配置：按单工作面运行，行为与当前一致；
- 所有新 API 的 `face` 参数可选，缺省使用 `default_face`；
- 旧前端不传 `face` 也能工作；
- 现有测试使用 `create_app(cfg, source)`，需要保留单工作面入口或让测试配置自动生成单面 profile；
- 旧 `var/` 不自动迁移，避免启动时意外复制大文件。

## 9. 测试与验收

自动化测试：

- `load_config`：扫描 profile 目录（仅 TOML）、任意数量工作面、默认面、`for_face` 的工作区路径隔离、工作面级算法覆盖、重复/非法 id 拒绝；
- `--faces-dir` / `YYZJ_FACES_DIR`：从不同目录加载 profile，代码无需改动；
- `FaceRegistry`：两个不同 `n_supports` 的面各自创建 DB/Service/模型目录；
- `XlsxPollingSource`：标准逐刀表新增行、重复行、列数不匹配、文件原子替换、读取失败重试；
- `OpcUaCutSource`：用 fake client/回放 CSV 产生快照，验证 `CutService.ingest → Service.ingest_cut → WebSocket` 全链路、重复刀去重、断线重连、OPC 面不影响其他面；
- `data.load_history`：标题行 + 列名行、只有列名行两种历史表；
- HTTP：`/faces`、`/status?face=`、两个面的审核/设置互不影响；
- WebSocket：连接不同 face 收到不同快照，切换 face 后旧消息不串；
- 训练器：`bootstrap --face` 只写该面 DB/模型目录；
- 迁移命令：旧 `var/` → `var/faces/40109/`，重复执行不覆盖。

手工验收：

1. 配置 40109（172 台）与另一个面（不同支架数/推进距离/源库）；
2. 分别 bootstrap；
3. 启动一个 `serve`、一个 `trainer`；
4. 前端切换两个面，确认四个面板、右侧压力表、审核、历史、模型、设置都跟随切换；
5. 在一个面审核/改阈值/上线模型，确认另一个面不变；
6. 切换回 40109，确认数据与模型仍正常。

## 10. 风险与限制

- **内存**：每个工作面会加载启用算法模型；工作面多、算法多时内存线性增长。首版按 2–5 个面设计，后续可改为按需加载/释放。
- **CPU**：每个面都有 `poll_source` 和每刀预测；工作面多时推理线程会竞争。可通过减少每面启用算法或降低轮询频率缓解。
- **训练串行**：一个 trainer 进程按面串行训练，某个面全量训练会延后其他面。首版接受，后续可拆分为每面一个 trainer。
- **数据库文件增多**：备份、磁盘监控从单库变成按面目录；`reset`/`check` 需要按面处理。
- **迁移**：旧 `var/` 需要一次性迁移；迁移前应停止 `serve`/`trainer`。
- **前端状态**：切换面时必须清空曲面缓存、审核/模型 tick，否则可能短暂显示上一个面的数据；设计中已列为必做项。

## 11. 实施顺序（设计通过后）

1. 配置层：`FaceProfile`、`for_face`、多面 TOML 解析、旧配置兼容；
2. `FaceRegistry` + 多面 `Hub` + API `face` 参数；
3. 训练器/模拟器/run.py 的面参数；
4. 前端工作面选择器、axios 拦截器、WS 重连、状态清理；
5. 迁移命令与文档；
6. 测试与现场验收。

## 12. 已做的决定

- 采用方案 B（每个工作面独立工作区）；
- 工作面通过 `configs/faces/*.toml` 动态发现，不在 `config.toml` 写死 `[faces.<id>]`；新增面只加 profile 文件；
- 每个面独立 DB、模型目录、设置、事件、训练请求、版本号；
- 服务端单进程、多 `Service`，前端切换靠 HTTP `face` 参数 + WebSocket 重连；
- 全局训练超参；工作面级 `source`/`n_supports`/`step_m`/`history_xlsx`/`algorithms`；
- 首版训练器按面串行，不做每面独立进程；
- 旧配置和旧 `var/` 保持兼容，迁移显式执行。

迁移目标以旧 `[face].id` 为准，而不是 `default_face`；若旧库中同时存在多个 `face_id`，迁移命令拒绝执行并提示人工拆分。

`serve` 仍然只写一份 `var/logs/serve.log`，每行带 `face=<id>` 前缀；训练器和模拟器是独立进程，可分别写各自工作面工作区的日志。迁移时把旧 `var/logs` 复制到旧 `[face].id` 的工作区。

`sim --face` 启动该面的 OPC UA mock 服务器，不再写 SQLite/远程数据库；现场 `serve` 与 mock 演示使用同一套 `source.type = "opcua"` 采集链路。mock 数据标记为 `mock`，可用 `purge_sim`（同时清理 `sim`/`mock`）/`reset --face` 清理。

现场接入面为 **221 台支架**；OPC UA 采集与 Excel 识别内核提取进主项目，作为 `source.type = "opcua"` 的一等数据源，直接更新前端、数据库和训练数据。标准 xlsx 仍可作为审计/回放输出，但不是实时链路的必经路径。

现有 221 台切刀识别模型结构匹配，但现场数据尚未到位，精度与候选刀准确性必须等现场回放/影子运行后再确认；主项目预测模型（RF_LSTM/LightGBM/PB_HGB）由 trainer 使用新入刀数据训练，切刀识别模型需单独维护。

## 13. 已确认的数据与算法口径

1. **数据来源**：每个工作面提供一份标准逐刀历史 `.xlsx`；现场实时数据来自 OPC UA，主项目内置 `OpcUaCutSource` 直接采集并调用内置切刀识别内核，实时更新前端、数据库和训练数据。`source.type` 只支持 `opcua`；本地演示由 `sim --face` 启动 OPC UA mock 服务器，走同一条 `source.type = "opcua"` 链路。
   `.xlsx` 源仅用于回放、人工核对和过渡；仓库里的 `datas/40201...` 原始 10 分钟采样文件用于反推转换规则，不属于主项目运行时输入。

2. **算法启用**：工作面级 `algorithms` 覆盖全局 `[algorithm]`。新工作面默认 `RF_LSTM`、`LightGBM`、`PB_HGB`；`PINN` 只有提供该面匹配的预训练包时才启用。缺少 PINN 包时 bootstrap 跳过该算法，其他算法继续，不阻塞该面上线。
