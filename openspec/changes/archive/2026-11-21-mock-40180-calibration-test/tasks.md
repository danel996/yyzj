# Tasks

## 1. 40180 数据拆分

- [x] 1.1 新增 `scripts/split_40180.py`，默认把 40108 总表前 800 刀写成历史、其余写成 mock，并校验刀号连续、支架列数为 221；运行脚本确认输出文件为 800 刀和 225 刀 <!-- comet-task:7bda632f-4111-49af-ba08-241814b49384 -->
- [x] 1.2 为拆分脚本增加单元测试，覆盖默认 800 拆分、输出文件名、原表不改写和刀号不连续时拒绝；运行 `pytest tests/test_split_40180.py` 通过 <!-- comet-task:06b70ad9-3795-4f97-89bd-ee01fcb3179e -->
- [x] 1.3 生成并保存 `datas/40180历史_1-800刀.xlsx`、`datas/40180mock_801-1025刀.xlsx`；用 pandas 读取确认行数分别为 800 和 225、列数为 224 <!-- comet-task:d75921c0-0f05-4877-aa1a-55cdf53d3e21 -->

## 2. 40180 mock

- [x] 2.1 新增 `yyzj/ingest/mock_opcua_40180.py`，实现 801–900 正常回放、暂停写 `-1`、恢复后 901–950 正常回放、951–1000 固定 2.5 MPa 停机段和结束后保持最后一帧；为阶段/帧选择逻辑增加单元测试并运行通过 <!-- comet-task:2363f34d-e439-4f80-813d-d71b04da3b6a -->
- [x] 2.2 在 mock 中增加可写节点 `demo/resume` 和控制台回车恢复，并保证 paused 阶段忽略 serve 的 `demo/start_cut`；用单元测试覆盖 paused 不改变阶段、resume 只前进一次 <!-- comet-task:44fcc5da-4fe4-43d5-94c2-daaddd3f4699 -->
- [x] 2.3 新增 `opcua_mock_server_40180.bat`，默认端口 40180；运行 `.pixi\envs\default\python.exe -m yyzj.ingest.mock_opcua_40180 --help` 确认参数和默认值 <!-- comet-task:3e8331f7-3f05-4a56-9723-fcdd7c0269bd -->
- [x] 2.4 在 `docs/现场与Mock运行.md` 和 `docs/仿真节奏与演示配置.md` 补充 40180 的分阶段启动、恢复和停机说明；按文档命令启动一次 mock 确认无启动错误 <!-- comet-task:c5ebe3ae-fd15-425a-8d13-fc6171eaa5fe -->

## 3. 40180 识别器

- [x] 3.1 新增 `recognizers/40180-20261121/` 逐刀快照识别器，复制 40086 判刀逻辑并增加“整帧压力都低于 `clean.min_valid_mpa` 时忽略”的门控；新增 `tests/test_recognizer_40180.py` 覆盖低压帧忽略、正常变化计刀和上一刀快照不被低压帧覆盖 <!-- comet-task:2001b317-7257-4901-b4e1-8cb1572efbd4 -->
- [x] 3.2 补充识别器 README，说明数据来源、无模型、低压门控和适用场景；运行 `pytest tests/test_recognizer_40180.py` 通过 <!-- comet-task:55b19014-897a-4e33-a527-5ce2b722d1fc -->
- [x] 3.3 运行 `.pixi\envs\default\python.exe run.py check`，确认新识别器被发现且冒烟通过 <!-- comet-task:393c5339-79c7-4b46-b18d-8d03db320733 -->

## 4. 演示面预设

- [x] 4.1 在 `web/src/views/faces/faceDefaults.ts` 增加 `demo_interval_seconds` 字段和 40180 预设（221 架、1.0 m、40180 端口、5 秒出刀、3600 秒业务间隔、40180 识别器）；更新 `faceDefaults.spec.ts` 并运行 `npm test -- faceDefaults` 通过 <!-- comet-task:771fa1a2-b770-4f91-a6d4-ad6134f8ea9c -->
- [x] 4.2 确认 40086 和 40109 预设的端口、支架数、识别器和默认出刀间隔未变化；运行现有 `faceDefaults.spec.ts` 全部通过 <!-- comet-task:55169265-60e7-4d93-989b-7765a9d3377e -->

## 5. 自动验收脚本

- [x] 5.1 新增 `scripts/accept_40180.py`，实现创建面、导入历史、bootstrap 训练、停止/启动 serve、标定 900、写 `demo/resume`、等待回放结束和生成 JSON/Markdown 报告；运行 `--help` 和 `--dry-run` 确认参数与步骤清单 <!-- comet-task:77cbc536-37d1-48a9-822c-56efe89c4aa7 -->
- [x] 5.2 为验收脚本的数据库校验、热力图校验和日志扫描逻辑增加单元测试；运行 `pytest tests/test_accept_40180.py` 通过 <!-- comet-task:e52d24db-a886-4a07-b1cd-16dfc37fb3be -->
- [x] 5.3 在脚本中只启用 LightGBM，并增加 30 分钟总截止时间和训练/回放分步超时，失败时保留证据；用模拟数据测试超时分支不吞掉错误 <!-- comet-task:5eeabcf7-27e3-4b0d-9ffd-5621c3037208 -->

## 6. 文档与入口

- [x] 6.1 更新 `README.md`，补充 40180 演示面的数据拆分、mock 启动顺序、5 秒加速回放、标定和 30 分钟验收命令；按文档命令路径逐条核对 <!-- comet-task:d657e710-1b4f-47f9-b108-ec0cad2ffea6 -->
- [x] 6.2 更新 `docs/现场与Mock运行.md` 的数据源列表和 40180 操作步骤，说明先启动 mock、暂停、启动 serve、标定 900、恢复的顺序，并写明两段回放合计不超过 1000 秒；文档中的命令可执行 <!-- comet-task:cd13037a-2643-428d-9cbc-72870dbd4e5c -->

## 7. 集成验收

- [x] 7.1 运行 `pytest tests/test_split_40180.py tests/test_recognizer_40180.py tests/test_accept_40180.py`、前端 `npm test` 和 `run.py check`，全部通过 <!-- comet-task:c13c9e30-e1a5-4cd7-99cb-a8cd49af08d7 -->
- [x] 7.2 运行 `scripts/accept_40180.py` 完整场景（5 秒一刀），确认总耗时不超过 30 分钟，报告显示库内末刀 950、存在第 901–950 刀、不存在第 951 刀之后、缺口为 801–900 <!-- comet-task:4acb3eee-8c65-40f6-8dde-6082e45cbbca -->
- [x] 7.3 用验收输出的面 id 打开刀号标定热力图，确认标定跳号 800→900、901–950 刀线和停机段灰色区间可见 <!-- comet-task:7d47d3cc-ca87-4839-aff4-8cebf0bd2dbc -->
- [x] 7.4 检查 `var/logs/serve.log` 和 mock 控制台，确认本次场景时间段内没有 `ERROR`、`CRITICAL`、启动失败或异常堆栈，并把结果写入验收报告 <!-- comet-task:7887f53f-0ab1-433a-88c7-c619d2f53ef0 -->
