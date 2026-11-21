# 40180 标定验收验证报告

- change：`mock-40180-calibration-test`
- 结论：**PASS**
- 验收工作面：`face-0029`
- 验收耗时：1083.3 秒（< 30 分钟）
- 验收报告：`var/acceptance-40180-20261121-222159/report.md`

## 完整性

| 项 | 结果 |
| --- | --- |
| 任务 | 21/21 完成 |
| 能力 | 2 个新能力 |
| 需求 | 11 条 ADDED 需求 |
| OpenSpec | `validate --strict` 通过 |

## 需求与证据

| 需求 | 实现/证据 |
| --- | --- |
| 40180 回放数据拆分 | `scripts/split_40180.py`；生成 800/225 行、224 列文件；`tests/test_split_40180.py` |
| 分阶段回放控制 | `yyzj/ingest/mock_opcua_40180.py`；801–900 → paused(-1) → 901–950；`tests/test_mock_opcua_40180.py` |
| 停机数据注入 | 951–1000 固定 2.5 MPa；`fault_cut_count=50`；验收 DB 末刀 950、951 后无刀 |
| 加速回放与总时长 | 5 秒/刀；验收 1083.3 秒；`accept_40180.py` 30 分钟截止 |
| 40180 演示面预设 | `web/src/views/faces/faceDefaults.ts`；`faceDefaults.spec.ts` |
| mock 与 serve 独立 | 验收先 mock 后 serve；暂停期间库内末刀保持 800 |
| 标定跳号记录缺口 | 标定 900 → 下一刀 901；缺口 800→900、100 刀 |
| 标定后继续计刀 | 901–950 全部入库；库内 850 刀 |
| 停机期间不增加刀号 | 951–1000 无新刀；无 mock 进度错位 |
| 热力图呈现 | `stalled=309`；901–950 刀线；800→900 标定线 |
| 验收过程无错误日志 | serve/mock 日志扫描无 ERROR/CRITICAL/异常；无“mock 进度不一致” |

## 检查记录

| 检查 | 结果 |
| --- | --- |
| `pytest` 全量 | 296 passed, 1 skipped |
| 40180 定向测试 | 28 passed |
| `npm --prefix web test` | 94 passed |
| `npm --prefix web run typecheck` | exit 0 |
| `python run.py check` | exit 0；40180 识别器冒烟通过 |
| `scripts/accept_40180.py` | PASS，1083.3 秒 |
| `openspec validate --strict` | 通过 |

## 设计一致性

- D1 独立拆分脚本：已实现。
- D2 独立 mock 模块：已实现。
- D3 四阶段状态机：已实现；验收通过。
- D4 固定 2.5 MPa、cut_index 冻结 950：已实现。
- D5 新快照识别器 + 低压门控：已实现并测试。
- D6 40180 预设 5 秒/3600 秒：已实现。
- D7 自动验收脚本：已实现并跑通。
- D8 热力图保持灰色停机带：未修改后端/前端热力图逻辑。

## 已接受偏差

- 热力图停机段显示灰色“停机/无有效读数”，不是白色 0–5 MPa；用户已确认保持现状（2026-11-21）。
- 业务刀间隔覆盖 1 小时以在 7 天窗口内看全 50 个停机间隔；用户已确认。
- 只训练 LightGBM，不评估预测精度；用户已确认以控制 30 分钟总时长。

## 独立审查

上一轮独立审查提出 10 个风险。已修复：cut_index 写入顺序、mock 端口预检、热力图动态窗口、日志轮转偏移、anchor 等待超时、数据库短暂锁重试、耗时判定顺序、拆分末刀下限、两帧一致分支测试、旧验收面清理。

最终集成审查发现并已修复：
- `FaceCreateDialog.vue` 缺少 40180 数据源单选项（Critical）；
- `source_kind` 类型与 `autoNames` 缺少 `40180`，切换数据源会把名称置空；
- `buildPayload` 未转发 `demo_interval_seconds`，40180 面会退回历史中位刀间隔。
修复后 `vue-tsc --noEmit`、`vitest`（94 项）和 `vite build` 均通过。

剩余为低风险/已知限制：自定义 `--history-cuts` 需同步文件名；日志扫描在默认保留进程时依赖行缓冲。

## 手动复核

验收 API 返回的 `face-0029` 热力图包含 800→900 标定线、901–950 刀线和 `stalled` 停机区间。需要浏览器复核时：

```bat
serve.bat
rem 打开 http://127.0.0.1:8000/faces/face-0029 → 刀号标定
```
