# 目标

修复「工作面压力分布」3D 面板在刀号标定后的两个可见缺陷：

1. 预测面板的曲面只占网格盒子的一小段，前面出现无数据的大片空白。
2. 曲面上悬停显示的工作面距离、工作面长度与顶部立柱压力面板的推进距离不一致。

修复后两个面板都使用绝对推进距离坐标；曲面只覆盖有数据的刀；x 轴与悬停提示统一用「推进距离」，避免与「工作面长度」混淆；悬停提示给出可核对的刀号、支架号、总长与压力。

# 背景与根因

- 预测面板的 x 轴起点取 `floor(forecast.base_distance_m - origin)`（`web/src/views/dashboard/components/InversionPanel.vue:322-324`），其中 `origin` 是实测窗口第一刀的距离。
- 标定把下一刀推到 `last_stored + (missed + 1) × step`（`yyzj/server/app.py:1093-1107`）。例：库内末刀 1025、标定到 1226，则第一预测刀是第 1227 刀、1227.0 m。
- 于是轴范围是 99…330，而 30 条预测行只落在 301…330，中间 202 m（201 刀缺口）没有任何数据行，形成截图中的大片空白。
- 同一套相对原点还让 tooltip 直接输出相对 x（`InversionPanel.vue:363-364`）：预测面板显示 305.0 m，实测面板显示 24.0 m，而顶部面板显示 1226.0 m / 926.0 m，无法交叉核对。
- 该空白在标定后、下一刀真实入库前持续存在；现场「OPC 检修暂停」期间正好长期停在这个状态。

# 范围

## 目录结构

```text
web/src/views/dashboard/components/InversionPanel.vue       修改：绝对距离轴、裁掉无数据区间、tooltip、副标题缺口
web/src/views/dashboard/components/InversionPanel.spec.ts    新增：轴范围 / tooltip / 缺口副标题单测
web/src/api/types.ts                                         修改：surface forecast 增加 gap_cuts 字段
yyzj/server/service.py                                       修改：surface_forecast 返回值增加 gap_cuts
tests/test_cut_semantics.py                                  扩展：断言标定后 surface forecast 的 gap_cuts
docs/comet/changes/surface-axis-fix/specs/dashboard-pressure-surface/spec.md  新增：完整目标规格
```

## 修改职责

- `InversionPanel.vue`：x 轴直接使用绝对 `distance_m`（缺失时退回 `cut_no`）；轴范围由实际数据行决定，实测保留最少 50 m 视角，预测不保留；x 轴名称与 tooltip 统一用「推进距离」；tooltip 输出刀号、推进距离、支架号、工作面总长与压力；预测副标题在 `gap_cuts > 0` 时追加缺口说明。
- `service.py`：`surface_forecast` 返回 `gap_cuts`（= `target - base_cut - 1`），供 3D 面板显示缺口，不改变任何预测数值。
- 测试：前端覆盖轴范围与 tooltip 文本；后端覆盖标定后 `gap_cuts` 与首条预测距离。

# 非目标

- 不改变预测算法、horizon 递推或任何压力数值。
- 不改变标定流程、`numbering_state`、`opc_gaps` 与历史刀号。
- 不修改顶部 2D 立柱压力面板、历史抽屉、热力图。
- 不在缺口处绘制过渡带或压缩区段。
- 不改变 `grid3D` 的 `boxWidth/boxDepth/boxHeight`、`viewControl` 与相机参数。
- 不修改原始 xlsx 与 `datas/` 下的回放数据。

# 约束

- 只用项目自带解释器 `.pixi\envs\default\python.exe run.py ...` 与 `npm --prefix web ...`。
- 代码注释、文档用中文；界面用词以 `docs/界面术语表.md` 为准。
- 现场为离线 Windows，前端产物由 FastAPI 托管，不引入新依赖。

# 用户决定

| 编号 | 决定 |
| ---- | ---- |
| Q1 | 预测轴只覆盖预测行范围，裁掉从基准刀到第一预测刀之间的缺口区间 |
| Q2 | x 轴刻度改用绝对推进距离 |
| Q3 | 接受预测面板相对实测面板的比例尺差异，以铺满盒子为目标 |
| Q4 | 缺口信息写入 3D 预测面板副标题，仅 `gap_cuts > 0` 时显示 |
| Q5 | 实测面板同样按实际数据范围定轴，保留最少 50 m 视角 |
| Q6 | `boxWidth/boxDepth/boxHeight/viewControl` 保持常量，10/20/30 刀只改轴量程 |
| Q7 | 两个面板的 x 轴与 tooltip 都用绝对推进距离 |
| Q8 | tooltip 的「工作面长度」改为工作面总长（支架数 × 架间距） |
| Q9 | tooltip 增加支架号（1 起），例如「支架 #8」 |
| Q10 | 工作面长度是恒定总长、无需改；「工作面距离」容易误解，tooltip 与两块 3D 面板的 x 轴名称统一改为「推进距离」 |

# 验收标准

| ID | 验收项 |
| -- | ------ |
| A1 | 标定后（基准第 1025 刀、预测第 1227–1256 刀）预测面板的 x 轴范围正好覆盖 1227.0–1256.0，曲面铺满盒子，轴内不存在无数据区间 |
| A2 | 预测面板 x 轴刻度与 tooltip「工作面距离」显示绝对推进距离（如 1231.0 m）；实测面板同样显示绝对距离（如 950.0 m），与顶部立柱压力面板的推进距离一致 |
| A3 | tooltip 显示支架号（1 起）、工作面总长（221 × 1.75 = 386.75 m）与顶板压力；不再把沿工作面的位置米数当作「工作面长度」 |
| A4 | 标定缺口 > 0 时，预测面板副标题显示「跨缺口 N 刀」（本例 201）；缺口为 0 时不出现该文字 |
| A5 | 切换 10/20/30 刀只改变 x 轴量程与曲面覆盖范围，`grid3D` 盒子尺寸与 `viewControl` 参数不变 |
| A6 | 正常实测窗口（第 926–1025 刀）的轴范围为 926.0–1025.0；数据不足 50 m 时轴仍保留至少 50 m 视角 |
| A7 | `npm --prefix web run check`（typecheck + vitest + build）与 `.pixi\envs\default\python.exe run.py test` 通过；新增测试覆盖 A1–A4 |
| A8 | 两块 3D 面板的 x 轴名称与 tooltip 距离字段都写作「推进距离」，「工作面距离」不再出现在面板与 tooltip 中 |

# 验收示例

- A1：标定后（基准第 1025 刀、预测第 1227–1256 刀）预测面板的 x 轴范围为 1227.0–1256.0，曲面铺满盒子，轴内不存在无数据区间。
- A2：预测面板刻度与 tooltip 的推进距离为绝对值（如 1231.0 m），实测面板同为绝对值（如 950.0 m），与顶部立柱压力面板一致。
- A3：tooltip 显示支架号（1 起）、工作面总长（221 × 1.75 = 386.75 m）与顶板压力，不再把沿工作面的位置米数当作「工作面长度」。
- A4：标定缺口 > 0 时预测面板副标题显示「跨缺口 201 刀」，缺口为 0 时不显示。
- A5：切换 10/20/30 刀只改变 x 轴量程与曲面覆盖范围，grid3D 盒子尺寸与 viewControl 参数不变。
- A6：实测窗口第 926–1025 刀的轴范围为 926.0–1025.0；数据跨度不足 50 m 时仍保留至少 50 m 视角。
- A7：`npm --prefix web run check` 与 `.pixi\envs\default\python.exe run.py test` 通过，新增测试覆盖 A1–A4。
- A8：两块 3D 面板的 x 轴名称与 tooltip 距离字段都显示「推进距离」，不再出现「工作面距离」。

# 来源覆盖

用户提供的两张截图用于定位缺陷，已完整读取，覆盖边界为图中呈现的面板状态与缺陷描述。

| 来源条目与位置 | 读取状态 | 需要保留的内容 | Spec 位置 | 验收 ID | 覆盖状态 | 理由 |
| -------------- | -------- | -------------- | --------- | ------- | -------- | ---- |
| S1：`12.png` 预测面板（30 刀） | complete | 标定后预测曲面只占盒子一小段，前方大片空白 | specs/dashboard-pressure-surface/spec.md「轴范围」 | A1、A5 | covered | 当前缺陷 |
| S2：`13.png` tooltip | complete | 预测面板显示「工作面距离 305.0 m、工作面长度 13 m」，与顶部 1226.0 m 不符 | specs/dashboard-pressure-surface/spec.md「悬停信息」 | A2、A3 | covered | 当前缺陷 |
| S3：用户文字描述（两轮） | complete | 移除空白、图形美观；距离与长度错误 | specs/dashboard-pressure-surface/spec.md 全部需求 | A1–A6 | covered | 当前需求 |
| S4：用户补充（本轮） | complete | 工作面长度是恒定总长；「工作面距离」应改叫「推进距离」，轴 label 一并改 | specs/dashboard-pressure-surface/spec.md「坐标口径」「悬停信息」 | A8 | covered | 当前需求，替代 S2/S3 中「工作长度错误」的表述 |
