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
```

先启动后端（仓库根目录）：

```bash
pixi run serve       # FastAPI + WebSocket，接口文档 /docs
pixi run sim         # 可选：OPC UA mock；默认合成压力，也支持 --scenario replay
```

开发态由 Vite 代理转发，WebSocket 代理保留原始 Host（服务端会校验 Origin 与 Host 同源）。

多工作面：顶栏工作面选择器切换后，会清空当前面的实时/曲面/审核/模型缓存，并按新
`face` 重连 WebSocket；页面布局与四个面板形式不变。

切换时还会调用 `POST /api/v1/faces/activate?face=<id>`：

- 服务端 `opc_mode = "all"` 时只更新默认面，所有面的 OPC 连接继续运行；
- 服务端 `opc_mode = "active"` 时停止旧面的 OPC 采集任务，再启动新面的采集任务。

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
    useRealtime.ts          页面挂载即加载工作面并连接 /ws/realtime?face=
    useClock.ts             顶栏时钟
  store/modules/screen.ts   实时状态中心：快照/读数/预测/告警/审核与模型变更
  constants/screen.ts       状态文案、标签配色、液压支架有效区间
  utils/format.ts           数值格式化、等级判断、支架号解析
  assets/styles/            深色主题变量（index.scss）与 Element Plus 覆写（element.scss）
  components/               ModulePanel / StatBox 通用壳
  views/dashboard/
    index.vue               顶栏 + 左侧 2×2 面板 + 右侧输出（4:1） + 数据审核/预警抽屉 + 模型管理 + 历史抽屉
    components/
      ScreenHeader.vue      标题、工作面选择器、连接/数据源/模型与实测 MAE、设置/历史/待处理入口、时钟
      InversionPanel.vue    工作面压力分布 3D 颜色映射曲面（实测/预测，echarts-gl surface）
      HydraulicPanel.vue    液压支架实测/预测曲线（mode=actual/prediction）
      OutputPanel.vue       右侧逐支架输出：上一刀实测 / 下一刀预测 / 差值，可切换显示
      ReviewDrawer.vue      数据审核 / 预警信息抽屉
      ModelDrawer.vue       模型管理：自动上线、训练阈值、版本列表与上线
      HistoryDrawer.vue     历史数据：按刀 / 按推进距离（当前工作面全部支架实测/预测/偏差）或按支架（跨刀曲线），支持 CSV
```

## 与后端的约定

- HTTP：`/api/v1/*`（工作面、审核、模型、训练、设置、历史刀），字段见 `src/api/types.ts`。
  `api/index.ts` 通过请求拦截器自动给所有请求追加当前 `face` 参数，组件不需要逐个传；
  切换面时额外调用 `POST /api/v1/faces/activate?face=<id>` 通知服务端换连。
- WebSocket：`/ws/realtime?face=<id>`，消息信封 `{ type, ts, data }`；页面处理
  `snapshot / reading / prediction / evaluation / alert / review_pending / review_updated /
  model_updated / settings_updated / train_progress`，`ping` 仅作心跳。
- 无需登录：写操作直接提交。审核“通过”前弹出警告框，确认后才导入审核后的数据。

## 图表数据来源

大屏只展示有真实数据源的内容，**不拼接任何前端模拟数据**：

- 液压支架：全部来自服务端（WebSocket 快照 + 每刀读数 + 预测 + `/cuts` 历史），阈值取 `settings.warn_mpa/danger_mpa`。实测用实线、预测用虚线，分两个面板显示。
- 工作面压力分布 3D 颜色映射：取 `/surface` 最近 100 刀（`SURFACE_WINDOW_CUTS`）的实测矩阵或未来 10/20/30 刀预测矩阵，x=工作面距离、y=工作面长度、z=顶板压力，绘制连续曲面并按压力着色；jet 色板、固定 0–60 MPa 色标、浅色坐标网格。无效读数按两侧最近有效值线性插值。
- 预警：只显示服务端告警（快照里的最近 20 条 + 后续实时消息），已合并到审核抽屉的“预警信息”页签。
- 历史数据：`/history/cuts` 提供刀列表，`/history/supports/{n}` 提供单支架跨刀序列，详情复用 `/review/cuts/{cut_no}`；旧服务端无 `/history/*` 时自动退回 `/cuts`。
- 审核抽屉：`/review/cuts`、`/settings`、`/train/*`（审核模式、忽略/确认/作废），全部为服务端数据。
- 模型管理：顶栏「设置」打开，使用 `/models`、`/settings`、`/train/*`。

改造前的 InSAR / 光纤应力 / 光纤振动 / FBG 面板与 `SIM_ALERTS` 演示告警已删除
（对应 `constants/insar.ts`、`telemetry.ts` 一并移除）。工作面压力分布已按真实支架压力恢复，
使用 `echarts-gl` 渲染；不再保留振动频率/速率/加速度等无数据源的 3D 模式。
若现场将来确有这些数据源，再按后端接口新增面板。
