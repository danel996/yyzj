# 40109 大屏前端（Vite + Vue3 + Element Plus）

大屏页面原先是单个 `web/index.html`（约 1500 行，内联 CSS/JS + `vendor/` 里的 echarts）。
现在改造成 Vite 工程：组件拆分、Element Plus 接管交互控件、echarts 走 npm 依赖，打包产物由 FastAPI 托管。

改造前的页面完整保留在 `legacy/`（含 `vendor/`），可独立打开作为回退/对照。

## 运行

```bash
cd web
npm install          # 首次
npm run dev          # 开发：http://localhost:5173，/api 与 /ws 代理到 127.0.0.1:8000
npm run build        # 生产：产物 web/dist，pixi run serve 会自动托管
npm run typecheck    # vue-tsc 类型检查
```

先启动后端（仓库根目录）：

```bash
pixi run serve       # FastAPI + WebSocket，接口文档 /docs
pixi run sim         # 可选：仿真数据源，每 10s 一刀
```

开发态由 Vite 代理转发，WebSocket 代理保留原始 Host（服务端会校验 Origin 与 Host 同源）。

## 目录

```
index.html                  Vite 入口（含首屏 loading）
vite.config.ts              base / 别名 / 代理 / 构建配置
vite/plugins/               vue、auto-import、components、compression 插件
src/
  main.ts                   Element Plus（深色主题 + 中文包）、Pinia、401 处理
  App.vue                   el-config-provider + 大屏页
  api/                      axios 实例与 /api/v1 接口（类型定义集中在 types.ts）
  composables/
    useECharts.ts           ECharts 生命周期 + ResizeObserver
    useRealtime.ts          页面挂载即连接 /ws/realtime
    useClock.ts             顶栏时钟
  store/modules/screen.ts   实时状态中心：快照/读数/预测/告警/审核与模型变更
  constants/screen.ts       状态文案、标签配色、液压支架有效区间
  utils/format.ts           数值格式化、等级判断、支架号解析
  assets/styles/            深色主题变量（index.scss）与 Element Plus 覆写（element.scss）
  components/               ModulePanel / StatBox 通用壳
  views/dashboard/
    index.vue               顶栏 + 左侧（液压支架 / 3D 反演）+ 右侧（预警）+ 抽屉
    components/
      ScreenHeader.vue      标题、连接/数据源/模型与实测 MAE、待审入口（积压高亮）、时钟
      InversionPanel.vue    围岩压力 3D 反演（172 支架压力扩散插值，echarts-gl）
      HydraulicPanel.vue    液压支架实测 + 下一刀预测（服务端驱动）
      AlertList.vue         服务端推送的告警（不含演示数据）
      ReviewDrawer.vue      数据审核 / 模型管理抽屉（el-drawer / el-table / el-segmented / ElMessage 等）
legacy/                     改造前的单文件大屏（回退用，现场验收通过后删除）
```

## 与后端的约定

- HTTP：`/api/v1/*`（审核、模型、训练、设置、历史刀），字段见 `src/api/types.ts`。
- WebSocket：`/ws/realtime`，消息信封 `{ type, ts, data }`；页面处理
  `snapshot / reading / prediction / evaluation / alert / review_pending / review_updated /
  model_updated / settings_updated / train_progress`，`ping` 仅作心跳。
- 无需登录：写操作直接提交。审核“通过”前弹出警告框，确认后才导入审核后的数据。

## 图表数据来源

大屏只展示有真实数据源的内容，**不拼接任何前端模拟数据**：

- 液压支架：全部来自服务端（WebSocket 快照 + 每刀读数 + 预测 + `/cuts` 历史），阈值取 `settings.warn_mpa/danger_mpa`。
- 3D 围岩压力反演：由当前刀 172 个支架压力沿工作面长度映射，并向宽度/深度做固定衰减，形成三维点云；不使用随机模拟数据。无效支架读数不参与反演。
- 预警：只显示服务端告警（快照里的最近 20 条 + 后续实时消息）。
- 审核抽屉：`/review/cuts`、`/models`、`/settings`、`/train/*`，全部为服务端数据。

改造前的 InSAR / 光纤应力 / 光纤振动 / FBG 面板与 `SIM_ALERTS` 演示告警已删除
（对应 `constants/insar.ts`、`telemetry.ts` 一并移除）。3D 围岩压力反演已按真实支架压力恢复，
使用 `echarts-gl` 渲染；不再保留振动频率/速率/加速度等无数据源的 3D 模式。
若现场将来确有这些数据源，再按后端接口新增面板。
