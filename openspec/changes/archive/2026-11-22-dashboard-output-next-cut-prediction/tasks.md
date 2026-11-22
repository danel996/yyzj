# Tasks

## 1. 表格副标题

- [x] 1.1 修改 `outputPanelSub`，按当前刀、预测目标刀和基准刀生成副标题，无预测时返回等待文案；同步更新 `panelTitle.spec.ts`。 <!-- comet-task:c5827128-b98b-453c-b158-770f2f8577a5 -->

## 2. 数据表改造

- [x] 2.1 `OutputPanel.vue` 改用 `store.prediction.series` 展示下一刀预测，算法集合跟随勾选，缺失预测显示「暂无预测」。 <!-- comet-task:72db0833-e019-481a-9df8-010e2242685a -->
- [x] 2.2 删除偏差列、偏差计算、事后预测请求和不再使用的状态，并保留实测 / 预测 / 全部视图切换。 <!-- comet-task:922ff6b6-5ab7-4e75-b890-0645e2860bc9 -->
- [x] 2.3 移除前端不再使用的 `fetchCutPredictions` 封装与 `CutPredictions` 类型。 <!-- comet-task:ea03920a-cc46-40cb-81f2-22badcdccb8b -->

## 3. 文档

- [x] 3.1 更新 `README.md` §5.1 与 `docs/界面术语表.md` 中数据表的列与预测口径说明。 <!-- comet-task:17277c70-9f0e-473c-b68b-c9892fa3b3c9 -->

## 4. 检查

- [x] 4.1 运行 `npm --prefix web run check`，确认 typecheck、vitest 和 build 通过。 <!-- comet-task:1b7e3781-dcd4-458d-8e94-772e17ce6e44 -->
