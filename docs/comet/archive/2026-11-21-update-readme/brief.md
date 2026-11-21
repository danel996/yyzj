# 目标

让 `README.md` 与当前代码一致：读者按 README 的命令、路径、接口和默认值操作时不踩空；同时让 dev/deploy 打包不再携带 Agent 工具目录。

# 范围

## 目录结构

### 修改

- `README.md`：逐节核对 §1–§7，修正所有与代码或实际行为不一致的内容。
- `scripts/package.py`：在 `ALWAYS_EXCLUDE` 中补充 Agent 工具目录，避免进入 dev/deploy 包。
- `docs/comet/changes/update-readme/brief.md`：本 change 的正式产物。

### 明确不建

- 不新建文档文件。

## 已核实的偏差

| 位置 | 现状 | 应为 | 证据 |
| --- | --- | --- | --- |
| `README.md:72`、`README.md:90` | 两个 `### 1.4`（「保留的命令」「没有 `.pixi` 目录时」） | 章节号唯一；优先把「没有 `.pixi`」并入 §1.2 部署，避免连带重编号 1.5–1.16 及其交叉引用 | 标题扫描 |
| `README.md:98` §1.5 其他命令表 | 缺 `python run.py export` | 表格补一行：导出当前工作面全部刀为标准逐刀 xlsx | `python run.py help` 列出 `export`；§6 已引用 `run.py export` |
| `README.md:829` §3 代码结构树 | 缺 `yyzj/logs.py`、`yyzj/maintenance.py`；算法目录缺文件和 `plugin.py`/`predictor.py`（rf_lstm 缺 `plugin.py`/`predictor.py`/`main.py`，lightgbm 缺 `plugin.py`/`predictor.py`，pinn 缺 `plugin.py`/`predictor.py`，pb_hgb 缺 `demo_nextcut.py`/`zhijia_nextcut.py`） | 与实际文件一致 | 目录扫描 |
| `README.md:1058` §5.2 API 表 | 缺 `GET /predictions/{cut_no}` | 补一行 | `yyzj/server/app.py:1378` |
| `README.md:1174` §7.1 | 「`pytest` 257 passed, 1 skipped；前端 78 passed（14 个测试文件）」，2026-11-19 | 重跑后按实际数字更新，并写明实测日期 | 本次实测 |
| `scripts/package.py:35` `ALWAYS_EXCLUDE` | 未排除 `.claude`、`.opencode`、`.agents`、`.codegraph`、`.comet` | 上述 5 个目录在 dev 和 deploy 两种模式下都不进包 | 目录体积实测：`.claude`+`.opencode` 约 43 MB、`.codegraph` 约 298 MB |

## 核对通过（无需改动）

- README 引用的 7 篇 `docs/*.md`、`web/README.md` 与 `datas/` 三个 xlsx 全部存在。
- §4.1.1、§4.2 的默认值与 `yyzj/config.py` 实测输出一致（`app/paths/clean/alerts/review/train/server/algorithm/pb_hgb/recognizer_train` 逐项比对）。
- §5.2 其余接口均在 `app.py` 中存在；`{id}` 与代码中的 `{face_id}` 属写法差异，不算缺项。
- §1.9 打包说明除 Q2 涉及的工具目录外，与 `scripts/package.py` 的 `ALWAYS_EXCLUDE` 和算法 `package_exclude` 一致。

# 关键决定

- Q1 → A：全量逐节校对，不只修已知偏差。
- Q2 → A：一并修 `scripts/package.py`，把 `.claude/`、`.opencode/`、`.agents/`、`.codegraph/`、`.comet/` 排除出 dev/deploy 包。
- §1.4 编号重复按在 §1.2 下新增二级标题的方式处理，避免重编号 1.5–1.16 及其交叉引用。

# 非目标

- 不修改业务逻辑、接口签名、配置默认值和数据库结构。
- 不重写 README 结构与文风；与代码一致的章节保持原文。
- 不修改 `docs/` 下其他文档；除非本次改动产生失效的交叉引用。
- 不新增 Agent 工具使用说明章节；只在打包排除和必要处提及目录。

# 验收示例

1. README 中 `### 1.x` 编号唯一且连续；不存在两个 `1.4`。
2. README §1.5 表格包含 `python run.py export`，描述与 `python run.py export --help` 一致。
3. README §3 代码结构树中列出的每个 `yyzj/` 与 `algorithms/` 文件都真实存在，且真实存在的同级文件都在树中。
4. README §5.2 包含 `GET /predictions/{cut_no}`，路径与 `app.py` 注册路径一致。
5. README §7.1 的 pytest 与前端测试数字等于本次实际运行结果，并标注实测日期。
6. `python scripts/package.py dev --dry-run` 与 `deploy --dry-run` 的 kept 列表都不含 `.claude`、`.opencode`、`.agents`、`.codegraph`、`.comet`。
7. README §1.9 的打包说明与 `scripts/package.py` 实际排除行为一致。
8. README 中引用的每个相对路径（文档、脚本、数据文件、接口）都能在仓库中找到或由代码注册。
