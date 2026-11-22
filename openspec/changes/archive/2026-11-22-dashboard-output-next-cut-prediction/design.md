# Design

## 数据来源

- 实测：沿用 `store.reading`，只在 `cut_no === currentCutNo(...)` 时取值，其余显示占位符。
- 预测：改用 `store.prediction`（WebSocket `prediction` / 快照），`target_cut` 即下一刀；按 `store.prediction.series` 取各算法 `values`，算法集合跟随 `store.selectedAlgorithms`。
- 表格不再调用 `api.fetchCutPredictions`，删除该调用及 `CutPredictions` 类型和前端封装。

## 展示规则

- 列：支架 / 实测 / 预测 `<算法>`；删除偏差列及其计算。
- 缺失预测：该算法无 `series` 条目时，预测单元格显示「暂无预测」；整体无预测时同样显示该文案。
- 副标题：`outputPanelSub` 改为接收 `prediction`，输出 `#K 实测 vs #目标 预测（基准 #基准）`；无预测时显示「等待下一刀预测…」。
- 版本信息：取 `prediction.series[].version`，格式沿用 `算法简称 版本`。
- 视图切换「实测 / 预测 / 全部」保留。

## 风险与边界

- `target_cut` 可能因标定跨缺口不等于 K+1，副标题必须使用实际目标刀号。
- 无 live 读数时 `currentCutNo` 由预测目标倒推，实测列仍按落库刀号校验，行为不变。
- 历史数据抽屉仍按单刀事后预测展示偏差，本次不改。

## 测试

- 更新 `panelTitle.spec.ts` 覆盖有预测、无预测、跨缺口目标刀。
- 运行 `npm --prefix web run check`（typecheck + vitest + build）。
