# 验证报告：dashboard-output-next-cut-prediction

日期：2026-11-22
工作区：`D:\code\yyzj`（master，current）
流程：Classic tweak

## 结论

大屏「支架立柱压力数据表」已改为当前刀实测 + 下一刀预测，偏差列和事后预测请求已删除；任务 6/6 完成，规格一致性通过。

## 检查证据

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| `npm --prefix web run check` | passed | typecheck 通过；vitest 17 个文件、98 个测试通过；vite build 成功 |
| `comet classic openspec -- validate ... --strict` | passed | `valid: true`，无 issue |

## 完整性

- 任务：6/6 完成（`tasks.md`）。
- 新能力 `dashboard-pressure-table` 的 5 条需求均已实现。

## 正确性

| 需求 | 实现位置 | 结论 |
| --- | --- | --- |
| 预测列展示下一刀预测 | `OutputPanel.vue:83-92`、`OutputPanel.vue:105-138` | 使用 `store.predictionSeries`，与预测面板同源 |
| 实测列保持当前刀 | `OutputPanel.vue:106-108` | 仍按 `reading.cut_no === K` 取实测 |
| 不展示偏差列 | `OutputPanel.vue:28-34` | 偏差列、差值和事后预测请求均已删除 |
| 缺失预测显示暂无预测 | `OutputPanel.vue:29`、`OutputPanel.vue:110-114` | 列保留，单元格显示「暂无预测」 |
| 副标题说明刀号对照 | `panelTitle.ts:95-99`、`OutputPanel.vue:140-146` | 使用实际 `target_cut` 与 `base_cut`，跨缺口正确 |

场景覆盖：

- 有下一刀预测：`OutputPanel.spec.ts:29` 覆盖实测、预测与表头。
- 单算法缺预测：`OutputPanel.spec.ts:46` 覆盖「暂无预测」。
- 标定跨缺口：`panelTitle.spec.ts` 的跨缺口用例覆盖目标刀与基准刀表头。
- 当前刀尚未落库：沿用原有 `hasCut` 判定，代码路径未改。

## 一致性

- 设计中的决策均已落实：预测改用 WebSocket 同源数据、删除事后预测请求、删除偏差列、保留三种视图。
- 后端接口未改，历史数据抽屉的偏差展示未改。

## 偏差与限制

- `review_mode=off`，按已确认配置跳过独立最终审查。
- 未在浏览器中连接真实 OPC/mock 做人工大屏验收；自动化检查覆盖组件渲染与排版逻辑。

## 最终评估

All checks passed. Ready for archive.
