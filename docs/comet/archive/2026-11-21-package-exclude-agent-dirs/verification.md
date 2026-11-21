---
generated_from_state_version: 9
---

# 验证

## 当前结果

- 结果: **验收通过，需要你确认**
- 验证情况: **已完成检查，但需要你确认验证结果**
- 目标周期: 1
- 迭代: 2
- 验证器尝试次数: 1
- 完成时间: 2026-11-21T05:31:51.233Z
- 摘要: A1/A2/A3 全部通过：ALWAYS_EXCLUDE 含 .dsh/.omp 且原 16 项零回退，dev/deploy 干跑 exit=0 且 kept 不含任何宿主目录，README §1.9 与 18 项逐项一致、config/ 矛盾已消除。

## 验收

| 编号 | 结果 | 来源 | 验收项 | 原因 |
| --- | --- | --- | --- | --- |
| A1 | passed | brief.md | `scripts/package.py` 的 `ALWAYS_EXCLUDE` 包含 `.dsh` 与 `.omp`。 | ALWAYS_EXCLUDE 18 项含 .dsh、.omp；与 HEAD 比较 16→18，added .dsh/.omp，removed none。 |
| A2 | passed | brief.md | `python scripts/package.py dev --dry-run` 与 `deploy --dry-run` 的 kept 列表都不含 `.dsh`、`.omp`，同时仍不含 `.claude`、`.opencode`、`.agents`、`.comet`、`.codex`、`.codegraph`、`.worktrees`。 | dev --dry-run kept (28)、deploy --dry-run kept (29)，均不含 .dsh/.omp/.claude/.opencode/.agents/.comet/.codex/.codegraph/.worktrees；忽略函数直测返回 ['.claude','.comet','.dsh','.omp']。 |
| A3 | passed | brief.md | README §1.9 的排除说明与 `ALWAYS_EXCLUDE` 逐项一致（含新增的 `.dsh/`、`.omp/`）。 | 程序化比对 18 项在 README §1.9 全部出现（missing none），config/ 已进排除段并有表头释义，矛盾消除。 |

## 检查

| Agent 报告的检查 | 结果 | 执行与证据 |
| --- | --- | --- |
| parse-always-exclude-vs-head | passed | 解析 package.py：HEAD 16 项 → 当前 18 项，added .dsh/.omp，removed none。 |
| readme-1-9-item-by-item | passed | 方向为代码→文档：18/18 present，MISSING none；.dsh/ 与 .omp/ 在 README.md:306；config/ 在 305 行且 309-310 有释义。 |
| package-dev-dry-run | passed | exit=0，root entries kept (28)，9 个禁用目录无命中。 |
| package-deploy-dry-run | passed | exit=0，root entries kept (29)，同样无命中。 |
| ignore-factory-direct | passed | 直接调用 _ignore_factory('dev')(ROOT, ['.dsh','.omp','.claude','.comet','web']) 返回 ['.claude','.comet','.dsh','.omp']，证明 .omp 不存在时也排除。 |
| diff-scope | passed | package.py 仅新增两项与注释；README 仅 §1.9 一个 hunk；未改包含逻辑与两种模式差异。 |

### Builder 报告的证据

以下为 Builder 报告，不等同于 Runtime 检查凭据或独立验收结果。

- source-always-exclude: passed — scripts/package.py:37-39 常量含 .dsh、.omp，原有 7 项一个未少。
- package-dev-dry-run: passed — root entries kept (28)，.dsh/.omp/.claude/.opencode/.agents/.comet/.codex/.codegraph/.worktrees/config 命中均为 False。
- package-deploy-dry-run: passed — root entries kept (29，含根目录 .pixi)，同样不含上述工具与运行时目录。
- readme-1-9-item-by-item: passed — 脚本从 package.py 解析出 ALWAYS_EXCLUDE 共 18 项（var, config, .venv, packages, .pytest_cache, .reasonix, .git, __pycache__, .code-review-graph, .claude, .opencode, .agents, .comet, .codegraph, .codex, .worktrees, .dsh, .omp），逐项在 README.md:295-311 检索：missing = []。上一轮的 config 缺口已补，并新增说明区分“配置文件”与 config/ 配置库。
- 已知限制: .omp 目录当前已不在工作区（被宿主工具清理），A2 中“kept 不含 .omp”是空过；排除依据是 A1 常量与对合成名单的 _ignore_factory 实测。目录恢复后仍会被排除。
- 已知限制: 只在 --dry-run 层面验证，未生成真实 zip；dry-run 与 copytree 共用同一 _ignore_factory。
- 已知限制: 12.png、13.png 仍在 kept 列表，按非目标未处理。

## 阻塞项

- **user**: Verification passed; user acceptance is required before Archive. — next: `await-user`

## 风险与跳过的工作

- 工作区存在与本次 diff 无关的删除：.omp/ 整个目录 122 个跟踪文件显示 D、.dsh/skills 下 13 个 SKILL.md 显示 D、AGENTS.local.md 被清空为 1 字节，疑似宿主插件迁移产生，提交前需确认来源。
- .omp 目录已不存在，A2 中该项在真实目录上属空验证，已用忽略函数直测补证；建议恢复后复跑一次。
- README 表格“包含”列仍单写“配置”，语义靠表后补充句消解。

## 之前的迭代

| 目标周期 | 迭代 | 尝试 | 结果 | 未解决项 | 摘要 | 完成时间 |
| ---: | ---: | ---: | --- | --- | --- | --- |
| 1 | 1 | 1 | fail | A3 | A1/A2 通过，但 README §1.9 漏列代码已排除的 config/ 且表格把“配置”写成包含项，A3 逐项一致不成立，判 fail。 | 2026-11-21T05:27:10.730Z |
| 1 | 2 | 1 | pass | — | A1/A2/A3 全部通过：ALWAYS_EXCLUDE 含 .dsh/.omp 且原 16 项零回退，dev/deploy 干跑 exit=0 且 kept 不含任何宿主目录，README §1.9 与 18 项逐项一致、config/ 矛盾已消除。 | 2026-11-21T05:31:51.233Z |



## 结论

A1/A2/A3 全部通过：ALWAYS_EXCLUDE 含 .dsh/.omp 且原 16 项零回退，dev/deploy 干跑 exit=0 且 kept 不含任何宿主目录，README §1.9 与 18 项逐项一致、config/ 矛盾已消除。
