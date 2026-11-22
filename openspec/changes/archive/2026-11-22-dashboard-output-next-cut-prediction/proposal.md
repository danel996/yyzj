# Proposal

## Why

大屏右侧「支架立柱压力数据表」目前把预测列显示为对当前第 K 刀的事后预测，并附带偏差列；右上预测面板显示的却是第 K+1 刀。同一屏两块区域口径不一致，操作员无法在表格里直接核对“当前实测 + 下一刀预测”。

## What Changes

- 表格预测列改为显示下一刀（预测目标刀）的各支架预测，算法集合跟随面板勾选。
- 删除偏差列，不再展示“预测 − 实测”的事后误差。
- 实测列仍显示当前第 K 刀；实测 / 预测 / 全部三种视图切换保留。
- 表格副标题改为当前刀实测与下一刀预测的对照，并带基准刀。
- 某算法没有下一刀预测时，预测单元格显示「暂无预测」，不显示空白或 0。
- 移除表格对 `GET /predictions/{cut_no}` 的调用和前端不再使用的相关类型/封装。
- 同步更新 README 与 `docs/界面术语表.md` 中的表格说明。

## Capabilities

### New Capabilities

- `dashboard-pressure-table`: 大屏「支架立柱压力数据表」的逐支架展示行为，包括当前刀实测、下一刀预测、算法列和缺失预测文案。

### Modified Capabilities

（无）

## Impact

- 前端：`web/src/views/dashboard/components/OutputPanel.vue`、`web/src/utils/panelTitle.ts` 及其单测、`web/src/api/index.ts`、`web/src/api/types.ts`。
- 文档：`README.md`、`docs/界面术语表.md`。
- 后端接口不变；`GET /predictions/{cut_no}` 仍保留给其他调用方。
