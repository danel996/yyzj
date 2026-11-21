# 目标

让 dev / deploy 打包不再携带新增的 Agent 宿主工具目录 `.dsh/`、`.omp/`，并让 README §1.9 的排除说明与 `scripts/package.py` 的实际排除行为保持一致。

# 范围

## 目录结构

### 修改

- `scripts/package.py`：`ALWAYS_EXCLUDE` 增加 `.dsh`、`.omp`，并同步该常量的中文注释。
- `README.md` §1.9：排除目录清单增加 `.dsh/`、`.omp/`。

### 明确不建

- 不新建文档文件，不动 `.gitignore`。

## 已核实的偏差

| 位置 | 现状 | 应为 | 证据 |
| --- | --- | --- | --- |
| `scripts/package.py:35` `ALWAYS_EXCLUDE` | 已排除 `.claude`、`.opencode`、`.agents`、`.comet`、`.codegraph`、`.codex`、`.worktrees`，但缺 `.dsh`、`.omp` | 两个目录一并排除 | `python scripts/package.py dev --dry-run` 的 `root entries kept` 含 `.dsh`、`.omp` |
| `README.md:304-307` §1.9 | 排除说明列到 `.codex/`、`.worktrees/`，未提 `.dsh/`、`.omp/` | 与 `ALWAYS_EXCLUDE` 一致 | 同上 |

## 核对通过（无需改动）

- `.dsh/` 约 9.1 MB（122 个文件）、`.omp/` 约 9.1 MB（122 个文件），都是宿主技能副本与钩子配置，不属于交付内容。
- `.codex/`（2 个文件）此前已在 `ALWAYS_EXCLUDE` 中，无需改动。
- 两种打包模式的其余差异（根目录 `.pixi/`、dev 的 `*.pyc`、各算法 `package_exclude`）本次不受影响。

# 关键决定

- 只补当前仓库真实存在的宿主目录，不顺带调整其他排除项或打包模式差异。
- 沿用既有写法：`.` 开头的宿主/工具目录统一放进 `ALWAYS_EXCLUDE`，不新增配置项。

# 非目标

- 不修改打包的包含逻辑、输出路径、压缩方式与两种模式的差异。
- 不处理工作区里未入库的 `12.png`、`13.png`。
- 不改业务代码、接口、配置默认值与数据库结构。

# 验收示例

1. `scripts/package.py` 的 `ALWAYS_EXCLUDE` 包含 `.dsh` 与 `.omp`。
2. `python scripts/package.py dev --dry-run` 与 `deploy --dry-run` 的 kept 列表都不含 `.dsh`、`.omp`，同时仍不含 `.claude`、`.opencode`、`.agents`、`.comet`、`.codex`、`.codegraph`、`.worktrees`。
3. README §1.9 的排除说明与 `ALWAYS_EXCLUDE` 逐项一致（含新增的 `.dsh/`、`.omp/`）。
