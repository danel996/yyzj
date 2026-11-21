---
change: mock-40180-calibration-test
design-doc: openspec/changes/mock-40180-calibration-test/design.md
base-ref: c161d3aa102f1609aadd750b56ba1eaddbefa907
archived-with: 2026-11-21-mock-40180-calibration-test
---

# 40180 标定验收实施计划

<!-- comet-task-authority: openspec/changes/mock-40180-calibration-test/tasks.md -->

## 范围与约束

- 数据源固定为 `datas/40108工作面矿压数据_左前立柱.xlsx`，不改原表。
- mock 与 serve 独立，墙钟 5 秒一刀；两段回放合计不超过 1000 秒。
- 只启用 LightGBM；完整验收不超过 30 分钟。
- 热力图保持灰色“停机/无有效读数”，不改成白色。
- 现有 40086 / 40109 演示行为不得改变。

## 依赖顺序

1. 数据拆分 → 2. mock → 3. 识别器 → 4. 前端预设 → 5. 验收脚本 → 6. 文档 → 7. 集成验收。

## 任务与验收

### 1. 数据拆分

- 1.1 新增 `scripts/split_40180.py`，默认前 800 刀历史；运行脚本确认输出 800/225 刀。
  <!-- comet-task-ref:7bda632f-4111-49af-ba08-241814b49384 -->
- 1.2 新增 `tests/test_split_40180.py`；`pytest` 通过。
  <!-- comet-task-ref:06b70ad9-3795-4f97-89bd-ee01fcb3179e -->
- 1.3 生成 `datas/40180历史_1-800刀.xlsx` 和 `datas/40180mock_801-1025刀.xlsx`；pandas 校验 800/225 行、224 列。
  <!-- comet-task-ref:d75921c0-0f05-4877-aa1a-55cdf53d3e21 -->

### 2. mock

- 2.1 新增 `yyzj/ingest/mock_opcua_40180.py` 的四阶段状态机；阶段选择单元测试通过。
  <!-- comet-task-ref:2363f34d-e439-4f80-813d-d71b04da3b6a -->
- 2.2 增加 `demo/resume` 与控制台回车，paused 阶段忽略 start；单元测试通过。
  <!-- comet-task-ref:44fcc5da-4fe4-43d5-94c2-daaddd3f4699 -->
- 2.3 新增 `opcua_mock_server_40180.bat`；`--help` 正常输出。
  <!-- comet-task-ref:3e8331f7-3f05-4a56-9723-fcdd7c0269bd -->
- 2.4 更新 mock 运行文档；按文档启动一次无错误。
  <!-- comet-task-ref:c5ebe3ae-fd15-425a-8d13-fc6171eaa5fe -->

### 3. 识别器

- 3.1 新增 `recognizers/40180-20261121/` 和低压门控；`tests/test_recognizer_40180.py` 通过。
  <!-- comet-task-ref:2001b317-7257-4901-b4e1-8cb1572efbd4 -->
- 3.2 补充 README；识别器测试通过。
  <!-- comet-task-ref:55b19014-897a-4e33-a527-5ce2b722d1fc -->
- 3.3 `run.py check` 发现新识别器且冒烟通过。
  <!-- comet-task-ref:393c5339-79c7-4b46-b18d-8d03db320733 -->

### 4. 前端预设

- 4.1 `faceDefaults.ts` 增加 `demo_interval_seconds` 和 40180 预设；`npm test -- faceDefaults` 通过。
  <!-- comet-task-ref:771fa1a2-b770-4f91-a6d4-ad6134f8ea9c -->
- 4.2 现有预设行为不变；相关前端测试通过。
  <!-- comet-task-ref:55169265-60e7-4d93-989b-7765a9d3377e -->

### 5. 验收脚本

- 5.1 新增 `scripts/accept_40180.py`；`--help`、`--dry-run` 正常。
  <!-- comet-task-ref:77cbc536-37d1-48a9-822c-56efe89c4aa7 -->
- 5.2 新增 `tests/test_accept_40180.py`；pytest 通过。
  <!-- comet-task-ref:e52d24db-a886-4a07-b1cd-16dfc37fb3be -->
- 5.3 只训练 LightGBM，30 分钟总截止与分步超时；超时测试通过。
  <!-- comet-task-ref:5eeabcf7-27e3-4b0d-9ffd-5621c3037208 -->

### 6. 文档

- 6.1 更新 `README.md` 的 40180 入口与验收命令；逐条可执行。
  <!-- comet-task-ref:d657e710-1b4f-47f9-b108-ec0cad2ffea6 -->
- 6.2 更新 `docs/现场与Mock运行.md` 的操作顺序与 1000 秒回放说明；命令可执行。
  <!-- comet-task-ref:cd13037a-2643-428d-9cbc-72870dbd4e5c -->

### 7. 集成验收

- 7.1 运行 Python/前端测试与 `run.py check`，全部通过。
  <!-- comet-task-ref:c13c9e30-e1a5-4cd7-99cb-a8cd49af08d7 -->
- 7.2 运行完整验收，30 分钟内完成，末刀 950、901–950 存在、951 之后不存在、缺口 801–900。
  <!-- comet-task-ref:4acb3eee-8c65-40f6-8dde-6082e45cbbca -->
- 7.3 打开热力图，确认 800→900 标定线、901–950 刀线、停机灰色区间。
  <!-- comet-task-ref:7d47d3cc-ca87-4839-aff4-8cebf0bd2dbc -->
- 7.4 检查 serve 日志和 mock 控制台无 ERROR/CRITICAL/异常堆栈，并写入报告。
  <!-- comet-task-ref:7887f53f-0ab1-433a-88c7-c619d2f53ef0 -->

## 风险处理

- 训练超时：只训练 LightGBM，超时保留工作面与日志。
- 标定前伪刀：暂停阶段写 `-1`，识别器整帧忽略。
- 停机首帧误计：新识别器低压门控。
- 重复运行留面：报告写面 id，人工清理。
