# 大屏前端（Vite + Vue3 + Element Plus）

前端是独立 Vite 工程，产物 `web/dist` 由 FastAPI 直接托管。页面分三部分：首页工作面列表、大屏（实测/预测/3D 曲面/审核/历史）、系统通用参数。

## 1. 运行

```bash
cd web
npm install          # 首次
npm run dev          # 开发：http://localhost:5173，/api 与 /ws 代理到 127.0.0.1:8000
npm run build        # 生产：产物 web/dist，serve.bat 会自动托管
npm run typecheck    # vue-tsc 类型检查
npm run test         # Vitest：14 个测试文件 / 78 例
npm run check        # typecheck + test + build，提交前跑一遍
```

先启动后端（仓库根目录）：

```bash
.pixi\envs\default\python.exe run.py serve
.pixi\envs\default\python.exe run.py sim      # 可选：40109 OPC mock
```

开发态由 Vite 代理转发，WebSocket 代理保留原始 Host（服务端会校验 Origin 与 Host 同源）。

多工作面：顶栏工作面选择器切换后，会清空当前面的实时/曲面/审核/模型缓存，并按新 `face` 重连 WebSocket。切换时还会调用 `POST /api/v1/faces/activate?face=<id>`：

- 服务端 `opc_mode = "all"` 时只更新默认面，所有面的 OPC 连接继续运行；
- 服务端 `opc_mode = "active"` 时停止旧面的 OPC 采集任务，再启动新面的采集任务。

Element Plus 组件由 `unplugin-vue-components` 按需引入；ECharts 只注册大屏用到的
折线/散点与 3D 曲面模块（`src/utils/echarts.ts`、`src/utils/echarts-gl.ts`）。

## 2. 首页（工作面总览）

`/` 是 `views/faces/FaceListView.vue`，采用三段式：顶部栏 → 工作面卡片网格 → 底部运维概览带。
0 个工作面时显示四步部署引导；卡片展示创建后的三步进度（OPC连接 → 历史数据 → 训练模型）和下一步操作。

- **新建工作面**：数据源预设 `40108 现场 OPC` / `40086 演示（221 架，40108 数据）` / `40109 演示（172 架）`；填写名称、支架数、每刀推进、支架间距、启用算法和检修时间。识别器按工作面名称自动给初值，首次“配置 OPC”时可确认/更换。
- **首次配置 OPC**：端点测试 + 详细设置（安全策略、账号、命名空间、NodeId 模板、支架范围、点位、采集周期、模拟时间步进、mock 演示出刀间隔）。保存后页面不再提供重新打开入口；需要变更按文档说明删除重建。
- **导入历史**：上传 xlsx 后直接写面库，每面只能一次；保存后打开训练对话框，但**不会自动开始训练**，需要手动点“开始训练”。
- **训练模型**：对话框每 2 秒刷新；点“后台运行”只关闭对话框，任务继续。首页检测到训练中时列表轮询提速到 3 秒，卡片显示“训练中 i/N · 查看 →”。
- **更多操作菜单**：训练模型 / 识别模型 / 算法参数 / 重连 OPC / 重新演示（仅 mock 面）/ 导出数据 / 刀号标定 / 删除工作面。
- **参数可编辑范围**：结构参数（id、支架数、间距、点位）不可改；OPC 配置首次保存后锁定；历史数据只能导入一次；按面算法参数可在“算法参数”调整；识别模型可训练/启用。
- **状态唯一口径**：`src/utils/faceState.ts` 的 `resolveFaceState()` / `resolveFaceSetup()` / `entryAllowed()` / `summarizeFaces()`，模板里不再单独拼状态文案。
- **顶部栏**：serve 健康胶囊 + “重启 serve”文字按钮 + “进入大屏” + “设置”；重启时整页显示 loading 遮罩，按“请求重启 → 停止服务 → 等待启动 → 刷新数据”提示进度。
- **设置对话框**：只保留“通用参数”，按 section 编辑 JSON；section 包括应用、路径、数据清洗、预警阈值、算法开关、PB_HGB、审核规则、训练策略、识别模型训练、服务。OPC 模拟已移除，改为独立程序 `opcua_mock_server_40109.bat` / `opcua_mock_server_40086.bat`。
- **删除工作面**：二次确认后同时删除配置、业务库、模型版本、识别 state、任务记录和关联日志；有排队/运行中任务时先提示取消。
- **OPC 重连**：卡片“更多操作 → 重连 OPC”调用 `POST /faces/{id}/opc/reconnect`，只唤醒采集循环立即重连；连接类错误每 5 秒自动重试，未连接时首页按 5 秒刷新状态。
- **轮询**：工作面与健康检查空闲时 15 秒，训练中列表 3 秒，任务/训练器/mock 30 秒；页面不可见时暂停。

## 3. 目录

```text
index.html                  Vite 入口（含首屏 loading）
vite.config.ts              base / 别名 / 代理 / 构建配置
vite/plugins/               vue、auto-import、components、compression 插件
src/
  main.ts                   Pinia、路由、Element Plus 按需组件、全局错误提示
  App.vue                   el-config-provider + 大屏页
  router/index.ts           首页/大屏路由、旧 chunk 自动刷新
  api/                      axios 实例与 /api/v1 接口（类型集中在 types.ts）
  composables/
    useECharts.ts           ECharts 生命周期 + ResizeObserver
    useClock.ts             顶栏时钟（支持 OPC 时钟偏差校正）
  store/modules/screen.ts   实时状态中心：快照/读数/预测/告警/审核/模型/设置
  constants/screen.ts       状态文案、规则文案、算法显示名/颜色、有效区间、SURFACE_WINDOW_CUTS
  config/index.ts           前端常量（抽屉空闲时间等）
  utils/
    format.ts               数值格式化、等级判断、支架号解析
    faceState.ts            首页状态、入口判定、部署进度与计数
    modelVersions.ts        模型版本筛选/分页/上线文案
    panelTitle.ts           实测第 K 刀 / 预测第 K+1 刀标题口径
    cutHeatmap.ts           刀号标定热力图分片与缩放
    renderThrottle.ts       重绘节流 + 结构不变只合并数据
    echarts.ts              ECharts 按需注册（折线/散点/组件）
    echarts-gl.ts           echarts-gl 按需注册（grid3D + surface）
  components/               ModulePanel / StatBox 通用壳
  views/faces/
    FaceListView.vue        首页：顶部栏 + 三步进度卡片 + 运维带
    FaceCreateDialog.vue    新建工作面：数据源预设、名称/支架数/每刀推进/算法/检修窗口
    components/
      PageHeader.vue        品牌、serve 状态、重启 serve、进入大屏、设置
      FaceCard.vue          卡片：身份/三步进度/指标/迷你曲线/OPC 状态/更多操作
      FaceOpcDialog.vue     首次配置 OPC：端点测试、安全策略、账号、NodeId、识别器
      FaceHistoryDialog.vue 导入历史 xlsx（支架数校验、体检结果）
      FaceTrainDialog.vue   训练模型/启动 trainer、进度、重新训练、后台运行
      FaceAlgoDialog.vue    按面算法参数覆盖（train/lightgbm/pb_hgb/pinn/clean）
      FaceRecognizerDialog.vue 识别模型训练、版本列表、启用/回退
      EmptyGuide.vue        空态部署引导 + 系统自检
      OpsBand.vue           最近任务 + 系统自检 + 日志弹窗
      SettingsDialog.vue    设置对话框（通用参数）
  views/system/             通用参数面板（按 section 编辑 JSON）
  views/dashboard/
    index.vue               门禁 → 顶栏 + 左侧 2×2 + 右侧数据表（4:1） + 抽屉/对话框
    components/
      ScreenHeader.vue      标题、工作面选择器、OPC 状态、重新演示、历史数据、设置菜单、时钟
      InversionPanel.vue    工作面压力分布 3D 颜色映射曲面（实测/预测）
      HydraulicPanel.vue    液压支架实测/预测曲线（mode=actual/prediction）
      OutputPanel.vue       右侧逐支架数据表：实测 / 预测 / 偏差，可切换显示
      ReviewDrawer.vue      数据审核 / 预警信息抽屉
      ModelDialog.vue       模型管理：数据源/在线版本/MAE/训练陈旧度、版本列表、人工上线/回滚、训练与阈值
      HistoryDrawer.vue     历史数据：按刀/按推进距离/按支架，支持 CSV 导出
      CutAnchorDialog.vue   刀号标定：现场已推进到 + 压力热力图
      CutHeatmap.vue        时间 × 支架号压力云图（按需加载）
```

## 4. 大屏门禁与实时连接

`views/dashboard/index.vue` 进入时先只加载工作面列表，按 `faceState.entryAllowed()` 判断：

- `loading`：正在读取工作面与训练状态；
- `error`：`/faces` 失败，显示原因和“立即重试”，每 5 秒自动重试；
- `missing`：URL 里的工作面不存在或已删除；
- `blocked`：未加载、待重启、模型缺失、训练未完成或部分算法未就绪；
- `ok`：才建立 WebSocket、调用 `activateFace`、拉取曲面并启动 30 秒曲面刷新。

因此被门禁挡住的直接 URL **不会**产生实时连接或切换服务端 OPC 连接。门禁期间每 5 秒刷新一次工作面状态，训练完成后自动进入大屏，无需手动刷新。

WebSocket 使用 `/ws/realtime?face=<id>`；服务端每 30 秒发送 `ping`，前端记录最后报文时间，超过 60 秒无消息视为半开连接并主动重连。顶栏不提供实时连接开关，断开后自动重连，避免与 OPC 连接状态混淆。

## 5. 构建、测试与静态交付

- 提交前执行 `npm run check`（typecheck + Vitest + build）；
- Vitest 覆盖入口判定、部署进度、面板标题口径、算法版本、压力热力图、图表合并/节流等；新增判定分支时应同步补用例；
- ECharts 走 `utils/echarts.ts` / `utils/echarts-gl.ts` 的按需注册，新增图表类型时需同步注册对应 chart/component；
- 构建产物由 FastAPI 直接托管：
  - `/assets/*` 带 hash，返回 `Cache-Control: public, max-age=31536000, immutable`；
  - `index.html` 返回 `Cache-Control: no-cache`，每次重新校验；
  - 文本资源由 `GZipMiddleware` 压缩（`minimum_size=1024`）。
- 因此重新执行 `npm run build` 后，普通刷新即可加载新版本；旧页面若请求到已删除的 chunk，路由会提示并自动刷新一次。

## 6. 与后端的约定

- HTTP：`/api/v1/*`（工作面、审核、模型、训练、设置、历史刀），字段见 `src/api/types.ts`。
  `api/index.ts` 通过请求拦截器自动给所有请求追加当前 `face` 参数；切换面时额外调用 `POST /api/v1/faces/activate?face=<id>` 通知服务端换连。
- WebSocket：`/ws/realtime?face=<id>`，消息信封 `{ type, ts, data }`；页面处理
  `snapshot / reading / live / prediction / evaluation / alert / review_pending / review_updated /
  model_updated / algorithms_updated / settings_updated / train_progress`，`ping` 作为心跳同时用于半开连接检测。
- 无需登录：写操作直接提交。审核“确认”前弹出警告框，确认后才把审核后的数据导入训练集。

## 7. 图表数据来源

大屏只展示有真实数据源的内容，**不拼接任何前端模拟数据**：

- 液压支架：全部来自服务端（WebSocket 快照 + 每刀读数 + 预测 + `/cuts` 历史），阈值取 `settings.warn_mpa/danger_mpa`。实测用实线、预测用虚线，分两个面板显示。
- 工作面压力分布 3D 颜色映射：取 `/surface` 最近 100 刀（`SURFACE_WINDOW_CUTS`）的实测矩阵或未来 10/20/30 刀预测矩阵，x=工作面距离、y=工作面长度、z=顶板压力，绘制连续曲面并按压力着色；jet 色板、固定 0–60 MPa 色标、浅色坐标网格。无效读数按两侧最近有效值线性插值。
- 预警：只显示服务端告警（快照里的最近 20 条 + 后续实时消息），已合并到审核抽屉的“预警信息”页签。
- 历史数据：`/history/cuts` 提供刀列表，`/history/supports/{n}` 提供单支架跨刀曲线，详情复用 `/review/cuts/{cut_no}`。
- 审核抽屉：`/review/cuts`、`/settings`、`/review/*`（审核模式、忽略/确认/作废），全部为服务端数据。
- 模型管理：顶栏「设置」打开，使用 `/models`、`/settings`、`/train/*`。
- OPC 连接状态：`/opc/status`，每 5 秒刷新；顶栏胶囊显示已连接/未连接，悬停或点击展开地址、IP/端口、液压支架台数、测点与点位数、采集周期、最近采集和错误。

改造前的 InSAR / 光纤应力 / 光纤振动 / FBG 面板与 `SIM_ALERTS` 演示告警已删除。
工作面压力分布按真实支架压力恢复，使用 `echarts-gl` 渲染；不再保留振动频率/速率/加速度等无数据源的 3D 模式。
若现场将来确有这些数据源，再按后端接口新增面板。
