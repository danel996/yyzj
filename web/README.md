# 大屏前端（Vite + Vue3 + Element Plus）

大屏页面原先是单个 `web/index.html`（约 1500 行，内联 CSS/JS + `vendor/` 里的 echarts）。
现在改造成 Vite 工程：组件拆分、Element Plus 接管交互控件、echarts 走 npm 依赖，打包产物由 FastAPI 托管。
旧版单文件页面已从仓库移除。

## 运行

```bash
cd web
npm install          # 首次
npm run dev          # 开发：http://localhost:5173，/api 与 /ws 代理到 127.0.0.1:8000
npm run build        # 生产：产物 web/dist，pixi run serve 会自动托管
npm run typecheck    # vue-tsc 类型检查
npm run test         # Vitest：faceState 判定逻辑
npm run check        # typecheck + test + build，提交前跑一遍
```

Element Plus 组件由 `unplugin-vue-components` 按需引入；ECharts 只注册大屏用到的
折线/散点与 3D 曲面模块（`src/utils/echarts.ts`、`src/utils/echarts-gl.ts`）。
构建产物的缓存与压缩策略见下文“构建、测试与静态交付”。

先启动后端（仓库根目录）：

```bash
pixi run serve       # FastAPI + WebSocket，接口文档 /docs
pixi run sim         # 可选：OPC UA mock；默认回放 40109 历史数据
```

开发态由 Vite 代理转发，WebSocket 代理保留原始 Host（服务端会校验 Origin 与 Host 同源）。

多工作面：顶栏工作面选择器切换后，会清空当前面的实时/曲面/审核/模型缓存，并按新
`face` 重连 WebSocket；页面布局与四个面板形式不变。

切换时还会调用 `POST /api/v1/faces/activate?face=<id>`：

- 服务端 `opc_mode = "all"` 时只更新默认面，所有面的 OPC 连接继续运行；
- 服务端 `opc_mode = "active"` 时停止旧面的 OPC 采集任务，再启动新面的采集任务。

## 首页（工作面总览）

`/` 是 `views/faces/FaceListView.vue`，采用三段式：顶部栏 → 工作面卡片网格 → 底部运维概览带。
0 个工作面时显示四步部署引导；卡片展示创建后的三步进度（OPC连接 → 历史数据 → 训练模型）和下一步操作。

> 下图为改版方案示意图；当前实现已移除状态概览条与筛选/搜索栏，界面与交互以本文字说明为准。

![首页 · 有工作面](../docs/homepage-redesign/a-faces.png)

![首页 · 空态引导](../docs/homepage-redesign/a-empty.png)

- **部署流程**：新建工作面（场景预设 / 名称 / 支架数 / 每刀推进 / 检修时间 / 启用算法）→ OPC连接（端点测试 + 详细设置）→ 导入历史 xlsx（保存后自动提交训练）→ 训练模型。
  卡片只展示后三步，因为“新建”在卡片出现时已经完成。检修时间可在新建时关闭（0/0），mock 连续回放不会被检修窗口暂停。
- **新建场景预设**：`ALZ 现场（221 架 / 1.0 m / 192.168.54.22:60020 / 60 s）` 与 `40109 回放（172 架 / 0.865 m / 127.0.0.1:4890 / 1 s）`；选中后仍可手工改支架数和每刀推进，默认选 ALZ 现场。
- **进入大屏**：入口在顶部栏，不放在工作面卡片上；所选算法全部就绪前禁用并提示原因，训练完成后从顶部系统级入口进入。多工作面可从下拉选择，大屏顶栏也能切换工作面。
- **训练任务**：训练对话框每 2 秒刷新；点“后台运行”只关闭对话框，任务继续。首页在检测到训练中时自动把列表轮询提速到 3 秒，卡片显示“训练中 i/N · 查看 →”，点卡片按钮或更多操作里的“训练模型”可重新打开进度。
- **训练中断提示**：历史已保存但训练未提交/中断时，卡片持续提示“重新训练”，点击后直接补交任务；训练完成但部分算法未就绪时提示“重试未就绪算法”。
- **创建后参数锁定**：工作面身份/结构参数、OPC、历史数据、训练参数保存后不再提供编辑入口；
  需要变更只能删除工作面后重新创建。大屏页也已移除“工作面配置”入口。
- **状态唯一口径**：`src/utils/faceState.ts` 的 `resolveFaceState()` / `resolveFaceSetup()` /
  `entryAllowed()` / `summarizeFaces()`，模板里不再单独拼状态文案。
- **顶部栏**：serve 健康胶囊 + “重启 serve”文字按钮 + “设置”；重启时整页显示 loading 遮罩，按“请求重启 → 停止服务 → 等待启动 → 刷新数据”提示进度。重启按钮在窄屏自动只显示图标。
- **设置对话框**：只保留“通用参数”；OPC 模拟已移除，改为独立程序 `opcua_mock_server.bat`，与现场 OPC 服务器一样提前启动。
- **新建入口**：空态引导、卡片区“+ 新建工作面”按钮，以及 1–2 个工作面时网格末尾的新建卡片。
- **删除工作面**：二次确认后同时删除配置、业务库、模型版本、识别 state、上传文件、任务记录和关联日志；
  有排队/运行中任务时先提示取消，不会强制删除。
- **OPC 连接状态**：卡片在地址前显示“已连接 / 连接中 / 未连接”；更多操作菜单为“训练模型 / 重连 OPC / 删除工作面”。重启 serve 是系统级操作，只在顶部栏提供。
- **数据**：`GET /faces` 增加 `pending_count`、`spark`/`spark_pred`（近 20 刀实测/预测峰值）、
  `spark_cut`、`clock_offset_seconds`、`source_configured`、`history_imported`；
  `GET /healthz` 增加 `pid`、`data_dir`、`data_writable`、`data_free_gb`。
- **OPC 配置**：端点/主机/端口/路径、安全策略、用户名/密码（密码不回显）、
  namespace、NodeId 模板、支架范围、点位和采集周期。不再提供“启用连接”开关；保存时固定启用，
  是否可用只由测试连接和大屏在线状态判断。
- **测试连接**：抽查首/中/尾支架，返回命名空间列表、DataType、StatusCode、SourceTimestamp 和逐点样本；
  页面显示样本表和警告（非 String、无效值、读取失败等）。
- **OPC 重连**：卡片“更多操作 → 重连 OPC”调用 `POST /faces/{id}/opc/reconnect`，只唤醒采集循环立即重连，不重启识别内核；
  连接类错误每 5 秒自动重试，未连接时首页按 5 秒刷新状态，卡片显示“重连中”。
- **轮询**：工作面与健康检查空闲时 15 秒，训练中工作面列表提速到 3 秒，任务/训练器/mock 30 秒；
  页面不可见时暂停，失败保留上次数据并只提示一次。

## 目录

```
index.html                  Vite 入口（含首屏 loading）
vite.config.ts              base / 别名 / 代理 / 构建配置
vite/plugins/               vue、auto-import、components、compression 插件
src/
  main.ts                   Pinia、路由、Element Plus 按需组件、全局错误提示
  App.vue                   el-config-provider + 大屏页
  router/index.ts           首页/大屏路由、旧 chunk 自动刷新
  api/                      axios 实例与 /api/v1 接口（类型定义集中在 types.ts）
  composables/
    useECharts.ts           ECharts 生命周期 + ResizeObserver
    （utils/renderThrottle.ts：重绘节流 + 结构不变只合并数据；utils/modelVersions.ts：模型版本筛选/分页/上线文案）
    useClock.ts             顶栏时钟（支持 OPC 时钟偏差校正）
  store/modules/screen.ts   实时状态中心：快照/读数/预测/告警/审核与模型变更
  constants/screen.ts       状态文案、标签配色、液压支架有效区间
  utils/format.ts           数值格式化、等级判断、支架号解析
  utils/faceState.ts        首页工作面状态、入口判定、部署进度与计数
  utils/faceState.spec.ts   Vitest：入口判定与部署进度
  views/faces/faceDefaults.spec.ts  Vitest：ALZ/40109 预设与 payload
  utils/echarts.ts          ECharts 按需注册（折线/散点/组件）
  utils/echarts-gl.ts       echarts-gl 按需注册（grid3D + surface）
  assets/styles/            深色主题变量（index.scss）与 Element Plus 覆写（element.scss）
  components/               ModulePanel / StatBox 通用壳
  views/faces/
    FaceListView.vue        首页：顶部栏 + 三步进度卡片 + 运维带
    FaceCreateDialog.vue    新建工作面：ALZ/40109 场景预设、名称/支架数/每刀推进/算法/检修窗口
    components/
      PageHeader.vue        品牌、serve 状态、重启 serve 文字按钮、进入大屏、设置
      FaceCard.vue          卡片：身份/三步进度/指标/迷你曲线/OPC 状态/下一步操作
      FaceOpcDialog.vue     配置 OPC 服务器（端点测试、安全策略、账号、NodeId）
      FaceHistoryDialog.vue 导入历史 xlsx（支架数校验、step_m 不一致警告）
      FaceTrainDialog.vue   训练模型/启动 trainer、任务进度、重新训练、后台运行
      EmptyGuide.vue        空态四步部署引导 + 系统自检
      OpsBand.vue           最近任务 + 系统自检 + 日志弹窗
      SettingsDialog.vue    设置对话框（通用参数）
  views/system/             设置面板：通用参数
  views/dashboard/
    index.vue               门禁 → 顶栏 + 左侧 2×2 面板 + 右侧输出（4:1） + 数据审核/模型/历史抽屉
    components/
      ScreenHeader.vue      标题、工作面名称/选择器、OPC 状态、连接开关、历史数据、设置菜单（数据审核/模型管理/刀号标定）、时钟
      InversionPanel.vue    工作面压力分布 3D 颜色映射曲面（实测/预测，echarts-gl surface）
      HydraulicPanel.vue    液压支架实测/预测曲线（mode=actual/prediction）
      OutputPanel.vue       右侧逐支架输出：上一刀实测 / 下一刀预测 / 差值，可切换显示
      ReviewDrawer.vue      数据审核 / 预警信息抽屉
      ModelDrawer.vue       模型管理：自动上线、训练阈值、版本列表与上线
      HistoryDrawer.vue     历史数据：按刀 / 按推进距离（当前工作面全部支架实测/预测/偏差）或按支架（跨刀曲线），支持 CSV
```

## 大屏门禁与实时连接

`views/dashboard/index.vue` 进入时先只加载工作面列表，按 `faceState.entryAllowed()` 判断：

- `loading`：正在读取工作面与训练状态；
- `error`：`/faces` 失败，显示原因和“立即重试”，每 5 秒自动重试；
- `missing`：URL 里的工作面不存在或已删除；
- `blocked`：未加载、待重启、模型缺失、训练未完成或部分算法未就绪；
- `ok`：才建立 WebSocket、调用 `activateFace`、拉取曲面并启动 30 秒曲面刷新。

因此被门禁挡住的直接 URL **不会**产生实时连接或切换服务端 OPC 连接。门禁期间每 5 秒刷新一次工作面状态，训练完成后自动进入大屏，无需手动刷新。

WebSocket 使用 `/ws/realtime?face=<id>`；服务端每 20 秒发送 `ping`，前端记录最后报文时间，超过 60 秒无消息视为半开连接并主动重连。顶栏不提供实时连接开关，断开后自动重连，避免与 OPC 连接状态混淆。

## 构建、测试与静态交付

- 提交前执行 `npm run check`（typecheck + Vitest + build）；
- Vitest 覆盖 `utils/faceState.ts` 的入口判定、部署进度和统计口径，新增判定分支时应同步补用例；
- Element Plus 由 `unplugin-vue-components` 按需引入，`main.ts` 不再全量 `app.use(ElementPlus)`；主题和全量 CSS 仍然保留，避免 `ElMessage` 等命令式组件的样式缺失；
- ECharts 走 `utils/echarts.ts` / `utils/echarts-gl.ts` 的按需注册，新增图表类型时需同步注册对应 chart/component；
- 构建产物由 FastAPI 直接托管：
  - `/assets/*` 带 hash，返回 `Cache-Control: public, max-age=31536000, immutable`；
  - `index.html` 返回 `Cache-Control: no-cache`，每次重新校验；
  - 文本资源由 `GZipMiddleware` 压缩（`minimum_size=1024`）。
- 因此重新执行 `npm run build` 后，普通刷新即可加载新版本，不再需要强制刷新；旧页面若请求到已删除的 chunk，路由会提示并自动刷新一次。

## 与后端的约定

- HTTP：`/api/v1/*`（工作面、审核、模型、训练、设置、历史刀），字段见 `src/api/types.ts`。
  `api/index.ts` 通过请求拦截器自动给所有请求追加当前 `face` 参数，组件不需要逐个传；
  切换面时额外调用 `POST /api/v1/faces/activate?face=<id>` 通知服务端换连。
- WebSocket：`/ws/realtime?face=<id>`，消息信封 `{ type, ts, data }`；页面处理
  `snapshot / reading / prediction / evaluation / alert / review_pending / review_updated /
  model_updated / settings_updated / train_progress`，`ping` 作为心跳同时用于半开连接检测。
- 无需登录：写操作直接提交。审核“通过”前弹出警告框，确认后才导入审核后的数据。

## 图表数据来源

大屏只展示有真实数据源的内容，**不拼接任何前端模拟数据**：

- 液压支架：全部来自服务端（WebSocket 快照 + 每刀读数 + 预测 + `/cuts` 历史），阈值取 `settings.warn_mpa/danger_mpa`。实测用实线、预测用虚线，分两个面板显示。
- 工作面压力分布 3D 颜色映射：取 `/surface` 最近 100 刀（`SURFACE_WINDOW_CUTS`）的实测矩阵或未来 10/20/30 刀预测矩阵，x=工作面距离、y=工作面长度、z=顶板压力，绘制连续曲面并按压力着色；jet 色板、固定 0–60 MPa 色标、浅色坐标网格。无效读数按两侧最近有效值线性插值。
- 预警：只显示服务端告警（快照里的最近 20 条 + 后续实时消息），已合并到审核抽屉的“预警信息”页签。
- 历史数据：`/history/cuts` 提供刀列表，`/history/supports/{n}` 提供单支架跨刀序列，详情复用 `/review/cuts/{cut_no}`；旧服务端无 `/history/*` 时自动退回 `/cuts`。
- 审核抽屉：`/review/cuts`、`/settings`、`/train/*`（审核模式、忽略/确认/作废），全部为服务端数据。
- 模型管理：顶栏「设置」打开，使用 `/models`、`/settings`、`/train/*`。
- OPC 连接状态：`/opc/status`，每 5 秒刷新；顶栏胶囊显示已连接/未连接，悬停或点击展开地址、IP/端口、液压支架台数、测点与点位数、采集周期、最近采集和错误。

改造前的 InSAR / 光纤应力 / 光纤振动 / FBG 面板与 `SIM_ALERTS` 演示告警已删除
（对应 `constants/insar.ts`、`telemetry.ts` 一并移除）。工作面压力分布已按真实支架压力恢复，
使用 `echarts-gl` 渲染；不再保留振动频率/速率/加速度等无数据源的 3D 模式。
若现场将来确有这些数据源，再按后端接口新增面板。
