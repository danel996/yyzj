---
generated_from_state_version: 6
---

# 验证

## 当前结果

- 结果: **验收通过，需要你确认**
- 验证情况: **已在实现会话中完成验收**
- 目标周期: 1
- 迭代: 1
- 验证器尝试次数: 1
- 完成时间: 2026-11-21T03:08:58.716Z
- 摘要: 8 项验收全部通过：README 章节编号、export 命令、结构树、predictions 接口、测试数字、打包干跑、§1.9 说明与路径引用均与代码/实测一致；另修正 7 处未列入初始清单的偏差（日志路径、长表说明、algorithm.primary、source 安全字段、auto_start_trainer/nominal_cut_minutes、counters 表、core/opcua 文件）。

## 验收

| 编号 | 结果 | 来源 | 验收项 | 原因 |
| --- | --- | --- | --- | --- |
| A1 | passed | brief.md | README 中 `### 1.x` 编号唯一且连续；不存在两个 `1.4`。 | 标题扫描：1.1–1.16 连续、唯一，不存在两个 1.4；原「没有 .pixi 目录时」已并入 §1.2 的 #### 子标题。 |
| A2 | passed | brief.md | README §1.5 表格包含 `python run.py export`，描述与 `python run.py export --help` 一致。 | README.md:106 新增 export 行；与 run.py cmd_export（--out 可选）和 exporter.export_to_file（默认 <工作面目录>/exports/）一致。run.py export --help 不是帮助开关，会直接导出，故按源码与实际行为核对。 |
| A3 | passed | brief.md | README §3 代码结构树中列出的每个 `yyzj/` 与 `algorithms/` 文件都真实存在，且真实存在的同级文件都在树中。 | yyzj/ 与 algorithms/ 下非 __init__.py 的 .py 文件全部在树中（tree_missing=0）；树中 .py 条目除 scripts/ 下两个文件外均有对应文件；树尾已注明省略 __init__.py。 |
| A4 | passed | brief.md | README §5.2 包含 `GET /predictions/{cut_no}`，路径与 `app.py` 注册路径一致。 | §5.2 新增 GET /predictions/{cut_no}?face=<id>，与 app.py:1378 的注册路径、返回字段 values/model_version/base_cut 一致。 |
| A5 | passed | brief.md | README §7.1 的 pytest 与前端测试数字等于本次实际运行结果，并标注实测日期。 | §7.1 写 259 passed, 1 skipped 与前端 86 passed（15 个测试文件），日期 2026-11-21；与本次 pytest（259 passed, 1 skipped）和 vitest（15 文件 / 86 passed）结果一致。 |
| A6 | passed | brief.md | `python scripts/package.py dev --dry-run` 与 `deploy --dry-run` 的 kept 列表都不含 `.claude`、`.opencode`、`.agents`、`.codegraph`、`.comet`。 | 两种 --dry-run 的 kept 列表都不含 .claude、.opencode、.agents、.codegraph、.comet（也不含 .codex、.worktrees）。 |
| A7 | passed | brief.md | README §1.9 的打包说明与 `scripts/package.py` 实际排除行为一致。 | §1.9 说明列出的排除项与 scripts/package.py 的 ALWAYS_EXCLUDE 一致（含 .codex/.worktrees/.codegraph），两种模式的差异（根目录 .pixi、dev 的 *.pyc）与代码一致。 |
| A8 | passed | brief.md | README 中引用的每个相对路径（文档、脚本、数据文件、接口）都能在仓库中找到或由代码注册。 | 4 个文档链接全部可解析；32 个仓库相对路径中唯一缺失的 datas/40109总推进距离矿压数据集.xlsx 已在 §2.2 明示不随仓库提供，并由 algorithms 的默认路径引用，属“由代码注册”。 |

## 检查

| Agent 报告的检查 | 结果 | 执行与证据 |
| --- | --- | --- |
| readme-heading-scan | passed | ### 1.x 顺序输出为 1.1–1.16，各出现一次，无重复 1.4 |
| structure-tree-vs-real-files | passed | 遍历 yyzj/ 与 algorithms/ 下所有非 __init__.py 的 .py，tree_missing=0；反向检查树中 .py 条目除 scripts/launch.py、package.py 外都能对应真实文件 |
| export-row-vs-source | passed | README.md:106 的 export 行与 run.py cmd_export 及 core/exporter.export_to_file（--out 可选，默认 <工作面目录>/exports/）一致 |
| package-dry-run | passed | dev --dry-run kept 27 项、deploy --dry-run kept 28 项，均不含 .claude/.opencode/.agents/.comet/.codegraph/.codex/.worktrees |
| readme-link-and-path-scan | passed | 4 个 Markdown 链接全部存在；32 个仓库相对路径中只有 datas/40109总推进距离矿压数据集.xlsx 不存在，该文件在 §2.2 已明确写“不随仓库提供”，并由 algorithms/*/main.py 的默认路径引用（代码注册） |
| api-route-and-config-check | passed | app.py 的 @api.get('/predictions/{cut_no}') 与 §5.2 行一致；Config 默认值打印结果与 §4.1.1/§4.1.2/§4.2 表格一致 |

### Builder 报告的证据

以下为 Builder 报告，不等同于 Runtime 检查凭据或独立验收结果。

- pytest: passed — .pixi\envs\default\python.exe -m pytest -q → 259 passed, 1 skipped, 14 warnings in 101.43s（目录 D:\code\yyzj）
- frontend-test: passed — cd web && npm run test → vitest run：15 个测试文件、86 passed，3.56s
- frontend-typecheck-build: passed — cd web && npm run typecheck → 无错误；npm run build → built in 1.09s
- readme-heading-scan: passed — 扫描 README 的 ### 1.x 标题：1.1–1.16 连续且唯一，无重复 1.4
- package-dev-dry-run: passed — python scripts/package.py dev --dry-run → kept 27 项，不含 .claude/.opencode/.agents/.comet/.codegraph/.codex/.worktrees
- package-deploy-dry-run: passed — python scripts/package.py deploy --dry-run → kept 28 项（含根目录 .pixi），同样不含上述目录
- structure-tree-vs-files: passed — yyzj/ 与 algorithms/ 下所有非 __init__.py 的 .py 文件都出现在 §3 结构树；树中以 .py 结尾的条目除 scripts/launch.py、package.py 外均能对应真实文件
- readme-relative-paths: passed — 提取 README 中 32 个仓库相对路径与 4 个 Markdown 链接逐个 Test-Path：除 datas/40109总推进距离矿压数据集.xlsx 外全部存在；该文件已按实际状态在 §2.2 标注「不随仓库提供」，并说明由代码默认读取
- config-defaults-vs-readme: passed — python -c 打印 Config 的 app/paths/clean/alerts/review/train/server/algorithm/pb_hgb/recognizer_train/source/recognizer/FaceCfg 默认值，与 §4.1.1、§4.1.2、§4.2 表格逐项一致
- api-routes-vs-readme: passed — 提取 app.py 中所有 @api 路由与 §5.2 表格比对：唯一缺项 GET /predictions/{cut_no} 已补齐；其余差异仅为 {id} 与代码中 {face_id} 的写法不同
- export-command-behavior: passed — python run.py export --help 不是帮助开关，实际执行导出：产物落在 var/faces/face-0024/exports/逐刀表_face-0024_1-422_<时间戳>.xlsx，与 §1.5 新行描述一致；核对后已删除该临时导出文件
- 已知限制: run.py export --help 不支持 help，会直接执行导出；A2 按真实导出行为与 run.py cmd_export 源码核对，而非帮助文本。
- 已知限制: §5.1 的版面细节（4:1 区域比例等）未逐条回归，仅核对了顶栏不显示版本/MAE/待处理数量与「高亮最优」默认关闭。
- 已知限制: 工作区中 .opencode/commands/* 的删除与 .agents/skills/comet-* 的新增来自 Comet 工具自身迁移，不属于本 change，未纳入提交。

## 阻塞项

- **user**: Verification passed; user acceptance is required before Archive. — next: `await-user`

## 风险与跳过的工作

- A8 的判定把“由代码注册”作为缺失长表文件的通过依据；若要求 README 引用路径必须在仓库中存在，该项应判失败。
- §5.1 的版面类描述（如 4:1 区域比例）未逐条回归，仅核对顶栏隐藏项与「高亮最优」默认关闭。
- 工作区中 .opencode/commands/* 的删除与 .agents/skills/comet-* 的新增来自 Comet 工具自身迁移，未纳入本 change 的提交范围。

## 之前的迭代

| 目标周期 | 迭代 | 尝试 | 结果 | 未解决项 | 摘要 | 完成时间 |
| ---: | ---: | ---: | --- | --- | --- | --- |
| 1 | 1 | 1 | pass | — | 8 项验收全部通过：README 章节编号、export 命令、结构树、predictions 接口、测试数字、打包干跑、§1.9 说明与路径引用均与代码/实测一致；另修正 7 处未列入初始清单的偏差（日志路径、长表说明、algorithm.primary、source 安全字段、auto_start_trainer/nominal_cut_minutes、counters 表、core/opcua 文件）。 | 2026-11-21T03:08:58.716Z |



## 结论

8 项验收全部通过：README 章节编号、export 命令、结构树、predictions 接口、测试数字、打包干跑、§1.9 说明与路径引用均与代码/实测一致；另修正 7 处未列入初始清单的偏差（日志路径、长表说明、algorithm.primary、source 安全字段、auto_start_trainer/nominal_cut_minutes、counters 表、core/opcua 文件）。
