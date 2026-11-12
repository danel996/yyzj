# 40109 工作面矿压预测系统

以 40109 工作面（172 台液压支架，每刀 0.865 m）的历史矿压数据为基础，实时读取对方数据库的新进刀数据，
预测每个支架**下一刀**的压力，并通过大屏把「现场实测」与「模型预测」放在一起展示。训练与预测分离：
训练器是独立进程，在后台按审核通过的新数据持续更新模型，不阻塞大屏。

设计细节（数据特征、模型、质检、接口、实施结果）已并入本文第 2、5、7 节；
已知问题与待办见 [`TODO.md`](TODO.md)。

---

## 1. 运行方式

**现场不安装 Python，也不安装 pixi。** Python 解释器与全部依赖已随项目放在 `.pixi/envs/default/` 里，
把整个项目目录拷过去就能跑。所有启动都通过 `run.py` 这一个入口，`.bat` 只是它的双击封装。

### 1.1 环境

| 项       | 说明                                                                                                              |
| -------- | ----------------------------------------------------------------------------------------------------------------- |
| 解释器   | 项目自带 `.pixi/envs/default/python.exe`（Python 3.10.9，含 TensorFlow 2.20 / scikit-learn / FastAPI 等全部依赖） |
| 体积     | 整个项目约 **2.3 GB**，其中 `.pixi/` 约 2.0 GB、`web/node_modules` 约 250 MB（可删）                              |
| 操作系统 | Windows 10 / 11 64 位。运行库（MSVC vcruntime、UCRT）已随 `.pixi` 一并携带                                        |
| Node.js  | **不需要**。前端产物 `web/dist` 已随项目提供                                                                      |

**只使用 `.pixi/envs/default/python.exe`**：`.bat` 直接调用它，找不到就报错退出，不会回退到系统 `python`
（避免现场机器上一个版本不对的 Python 被误用）。手工执行命令时请写完整路径：

```bat
.pixi\envs\default\python.exe run.py check
```

`check.bat` 第一行会打印实际使用的解释器，并核对它是不是项目自带的那个。

### 1.2 部署：复制目录

1. 在开发机上清空运行数据：双击 `reset.bat`（等价于直接删除 `var/` 目录），避免把仿真数据和模型带到现场。
2. 把**整个项目目录**复制到现场机器，建议放在类似 `D:\yyzj\` 的英文短路径（中文与空格路径经实测可用，但批处理日志更易读）。
3. 双击 **`check.bat`**，应看到 `解释器：...\.pixi\envs\default\python.exe（项目自带 .pixi）` 和全绿勾选。
4. 首次使用执行一次 `bootstrap.bat`（导入历史数据并训练 v0001）。

复制时可以**不带**、以减小体积：`web/node_modules\`（只在改前端时需要）、`var\`（本地库与模型，首次运行会重建）、
`wheels\`（离线安装包，自带解释器时用不到）。

**不能删**：`.pixi/` 必须保持相对位置不变（解释器按自身目录定位依赖，路径可以变，但相对结构不能变）。
不要用 `git clone` 或只拷源码——`.pixi/` 在 `.gitignore` 里，克隆下来不会有解释器。推荐用 U 盘/压缩包整目录复制。

### 1.3 启动（仿真验收）

双击顺序不限，**建议先 `bootstrap.bat` 跑完再开其他三个**：

| 双击            | 等价命令                  | 作用                                                                         |
| --------------- | ------------------------- | ---------------------------------------------------------------------------- |
| `bootstrap.bat` | `python run.py bootstrap` | 按工作面 profile 导入历史并训练/恢复初始模型（首次约几分钟）                 |
| `sim.bat`       | `python run.py sim`       | 启动 OPC UA mock 服务器，现场/本地都走 `source.type = "opcua"` 链路          |
| `serve.bat`     | `python run.py serve`     | 多工作面大屏 <http://127.0.0.1:8000/>，接口文档 `/docs`                      |
| `trainer.bat`   | `python run.py trainer`   | 训练器守护进程，按工作面遍历并自动更新模型                                   |
| `check.bat`     | `python run.py check`     | 环境与工作面 profile 自检                                                    |
| `migrate-faces.bat` | `python run.py migrate-faces` | 旧单工作面 `var/` 迁移到 `var/faces/<旧face>/`                        |

所有命令后面的参数原样透传，例如 `serve.bat --host 0.0.0.0 --port 8080`、`sim.bat --face alz_mock`。

> 当前版本已支持多工作面。没有 `configs/faces/*.toml` 时仍按旧单工作面 `[face]` 运行；
> 复制 `configs/faces.example/*.toml` 到 `configs/faces/` 后自动切换为多工作面。详见 **1.12 节**。

所有 `.bat` 都通过 `scripts/launch.py` 启动：它在 Windows Job Object 中运行 `run.py`，
按 Ctrl+C 或关闭控制台时会结束整棵 Python 进程树，不会留下后台 `python.exe`。
直接执行 `python run.py ...` 时不经过这层保护，由 Python 自身处理 Ctrl+C。

不启动 `sim.bat` 或现场 OPC UA 时，`serve` 会等待数据接入，大屏无新数据——这是预期行为，不是故障。

### 1.4 没有 `.pixi` 目录时

运行时就是 `.pixi/` 本身，**没有安装步骤**。如果复制时漏了它，`check.bat` 会直接报
`Bundled interpreter not found`。处理办法是把 `.pixi` 目录补齐（重新整目录复制），
而不是临时去装 Python——`.bat` 不会回退到系统解释器。

`requirements.txt` 仅在开发机上重建 `.pixi` 环境时作为版本对照，现场用不到。

### 1.5 其他命令

不用批处理时，直接 `python run.py <命令>`（参数含义见 `python run.py help`）：

| 命令                                               | 说明                                                                                        |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `python run.py test`                               | pytest（用临时 `var/` 和小模型，不影响正式数据）                                            |
| `python run.py reset`                              | 清空运行数据：删除整个 `var/`（本地库、模型版本、仿真库），回到首次运行前。对接真实库前执行 |
| `python run.py trainer once --mode full`           | 立即训练一次，不跑守护进程                                                                  |
| `python run.py trainer bootstrap --algorithm LightGBM` | 训练 LightGBM 初始版本（首次接入时执行）                                                |
| `python run.py trainer bootstrap --algorithm PINN` | 导入 PINN 交付包预训练权重为平台版本                                                        |
| `python run.py trainer bootstrap --algorithm PB_HGB` | 训练 PB_HGB（物理基线+HGB 修正）初始版本                                                    |
| `python run.py eval-horizon --csv var/horizon.csv` | 多步预测误差增长评估，仅研究用，不对外                                                      |
| `python run.py web-build`                          | 构建前端（需 Node.js；首次会自动 `npm install`）                                            |

`web/dist` 不存在时 `serve` 只提供 API，并在启动日志中提示先执行 `web-build`（或 `cd web && npm install && npm run build`）。

### 1.6 开发环境搭建（pixi / pip）

> 现场部署**不需要本节**：直接复制整个项目目录（含 `.pixi/`）即可，见 1.2 节。
> 本节面向需要改代码、重建依赖、跑测试或训练模型的开发机。

**最快路径**：如果仓库已带 `.pixi/`，无需安装 pixi 或 pip，直接执行
`.pixi\envs\default\python.exe run.py check` 即可；只有 `.pixi/` 缺失、损坏或需要升级依赖时，才需要下面的重建步骤。

#### 1.6.1 安装 pixi（pixi.sh）

pixi 是项目的依赖与任务管理器，负责创建 `.pixi/envs/default` 环境。Windows 推荐用官方 PowerShell 脚本安装：

```powershell
powershell -ExecutionPolicy ByPass -c "irm -useb https://pixi.sh/install.ps1 | iex"
```

Linux / macOS 使用官方 shell 安装脚本（即通常所说的 pixi.sh）：

```bash
curl -fsSL https://pixi.sh/install.sh | bash
```

也可以使用 Homebrew：

```bash
brew install pixi
```

安装完成后**重开终端**（或重新加载 shell 配置），确认可用：

```bash
pixi --version
```

如果提示找不到命令，把安装目录加入 `PATH`：

```powershell
# Windows
$env:Path = "$env:USERPROFILE\.pixi\bin;$env:Path"
```

```bash
# Linux / macOS
export PATH="$HOME/.pixi/bin:$PATH"
```

#### 1.6.2 方式 A：pixi（推荐）

项目已提交 `pixi.toml` 与 `pixi.lock`，依赖版本固定；当前使用官方 conda-forge / PyPI 索引（清华镜像对 pixi 请求会返回 403）。首次安装会下载 Python、TensorFlow、PyTorch 等依赖，耗时取决于网络。

```bash
cd D:\code\yyzj
pixi install          # 按 pixi.lock 创建/复用 .pixi/envs/default
pixi run check        # 环境自检
pixi run bootstrap    # 首次导入历史数据并训练 v0001
pixi run test         # 跑测试
```

日常开发常用任务（全部等价于 `python run.py ...`）：

```bash
pixi run sim          # 仿真对方数据库
pixi run serve        # 大屏 + API，http://127.0.0.1:8000/
pixi run trainer      # 训练器守护进程
pixi run reset        # 清空 var/
pixi run web-install  # 安装前端依赖
pixi run web-dev      # 前端开发服务器
pixi run web-build    # 构建 web/dist
```

需要交互式环境时：

```bash
pixi shell
python run.py check
```

注意：

- 仓库里如果已经带了 `.pixi/`，`pixi install` 会复用它，不会重复下载；只有 `.pixi/` 缺失或 `pixi.lock` 变化时才需要重建。
- 当前 `pixi.toml` 的 `platforms` 只有 `win-64`。如果要在 Linux/macOS 上用 pixi，需要先在 `pixi.toml` 的 `platforms` 中加入对应平台（如 `linux-64`、`osx-arm64`）再执行 `pixi install`。
- 前端依赖不由 pixi 管理，需要单独安装 Node.js 20.19+ 后执行 `pixi run web-install` 或 `npm --prefix web install`。

#### 1.6.3 方式 B：pip + venv（备用）

不想安装 pixi、或需要临时验证 `requirements.txt` 时，可以用系统 Python 建虚拟环境。Python 必须是 **3.10–3.13**（TensorFlow 2.20 的轮子限制）。Windows 上用 `py -0p` 查看已安装版本；如果默认 `python` 是 3.14，创建 venv 时请显式指定，例如 `py -3.12 -m venv .venv`。

Windows：

```bat
python -m venv .venv
.venv\Scripts\activate
python -m pip install -U pip
python -m pip install -r requirements.txt -i https://pypi.org/simple
python run.py check
```

Linux / macOS：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -r requirements.txt -i https://pypi.org/simple
python run.py check
```

使用 venv 时注意：

- **不要用 `.bat` 启动**：`.bat` 固定调用 `.pixi\envs\default\python.exe`，不会使用当前激活的 venv。请直接用 `python run.py serve / bootstrap / trainer / test`。
- `requirements.txt` 与 `pixi.toml` 版本一致；如果只改依赖，优先改 `pixi.toml` 并让 pixi 重新锁定，避免两套环境漂移。
- 首次安装 TensorFlow、PyTorch、scikit-learn 等依赖体积较大，建议使用上面的官方 PyPI 索引。

#### 1.6.4 前端开发

前端是独立的 Vite + Vue3 工程，不使用 Python 环境：

```bash
cd web
npm install
npm run dev       # http://localhost:5173，/api 与 /ws 代理到 8000
npm run build     # 产物 web/dist，由 serve 直接托管
npm run typecheck
```

Node.js 要求 20.19+；`node_modules/` 可删除，首次重新安装即可。

#### 1.6.5 开发与现场部署对照

| 场景                  | 推荐方式           | 关键命令                                                         | 说明                                                       |
| --------------------- | ------------------ | ---------------------------------------------------------------- | ---------------------------------------------------------- |
| 开发机，已有 `.pixi/` | 直接用项目环境     | `.pixi\envs\default\python.exe run.py check`                     | 最快；不需要安装 pixi，也不需要重建依赖                    |
| 开发机，首次/重建     | pixi               | `pixi install` → `pixi run bootstrap`                            | 推荐；按 `pixi.lock` 锁定版本                              |
| 开发机，不想装 pixi   | pip + venv         | `pip install -r requirements.txt` → `python run.py ...`          | 备用方案；不要用 `.bat`                                    |
| 现场，标准部署        | 整目录复制         | `check.bat` → `bootstrap.bat`                                    | **不安装 Python、不安装 pixi**，解释器随 `.pixi/` 一起复制 |
| 现场，补装数据库驱动  | pip 到项目环境     | `.pixi\envs\default\python.exe -m ensurepip` → `pip install ...` | 见 1.8 节；离线用 `wheels\`                                |
| 现场，`.pixi` 损坏    | 重新复制或异地重建 | 在联网 Windows 机器 `pixi install`，再整目录复制                 | 不建议在现场重新装 Python 依赖                             |

pixi 只解决开发机上的依赖锁定与任务入口，**现场标准启动路径始终是 `.bat` + 自带 `.pixi` 解释器**。

### 1.7 对接现场数据库（旧单工作面兼容）

> 新版本现场实时接入请用 **OPC UA**（见 1.12 节）；本节 SQL 数据源仅保留给旧单工作面/测试兼容，新的工作面 profile 不再接受 `source.type = "sql"`。

1. 申请**只读**账号（至少需要目标表的 `SELECT` 权限）；
2. 按 1.8 节安装对应数据库驱动；
3. 改 `config.toml [source]`：`url`、`table`、四个字段映射列名、`tag = "remote"`；
4. 停掉 `sim.bat`，双击 `reset.bat` 清空 `var/`（本地库、模型、仿真库一并删除），再重新 `bootstrap.bat`；
5. 重启 `serve.bat` 与 `trainer.bat`，跑 `check.bat` 确认数据源地址。

### 1.8 数据库支持与驱动安装

`yyzj/ingest/sources.py` 基于 SQLAlchemy 2.0，通过反射读取对方宽表，查询由 SQLAlchemy 按数据库方言生成。
**代码层面支持所有 SQLAlchemy 能连接的数据库；项目当前只内置 SQLite，其它数据库需要自行安装驱动。**

| 数据库          | SQLAlchemy URL 示例                                                                                             | 所需驱动                          | 当前状态                     |
| --------------- | --------------------------------------------------------------------------------------------------------------- | --------------------------------- | ---------------------------- |
| SQLite          | `sqlite:///var/sim_remote.db`                                                                                   | 无（Python 标准库）               | **开箱即用**，默认与测试使用 |
| MySQL / MariaDB | `mysql+pymysql://user:password@host:3306/dbname`                                                                | `PyMySQL`                         | 安装驱动后可用               |
| SQL Server      | `mssql+pyodbc://user:password@host:1433/dbname?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes` | `pyodbc` + 操作系统级 ODBC Driver | 安装驱动后可用               |
| Oracle          | `oracle+oracledb://user:password@host:1521/?service_name=ORCL`                                                  | `oracledb`                        | 安装驱动后可用               |
| PostgreSQL      | `postgresql+psycopg://user:password@host:5432/dbname`                                                           | `psycopg`                         | 安装驱动后可用               |

安装驱动时**必须装进项目自带的 `.pixi` 解释器**（现场不要使用系统 Python）。自带环境默认没有 pip，
首次安装前先引导一次（离线可用，无需联网）：

```bat
:: 只需执行一次，把 Python 自带的 pip 安装到 .pixi 环境
.pixi\envs\default\python.exe -m ensurepip

.pixi\envs\default\python.exe -m pip install PyMySQL
.pixi\envs\default\python.exe -m pip install pyodbc
.pixi\envs\default\python.exe -m pip install oracledb
.pixi\envs\default\python.exe -m pip install "psycopg[binary]"
```

SQL Server 除了 `pyodbc`，还需要在 Windows 上安装 **Microsoft ODBC Driver 18 for SQL Server**；内网证书不受信任时可加
`TrustServerCertificate=yes`（或用 DSN 方式配置）。

现场机器不能联网时，先在开发机下载 wheel，再把 `wheels\` 目录随项目复制过去：

```bat
:: 开发机（联网）
.pixi\envs\default\python.exe -m pip download -d wheels PyMySQL

:: 现场（离线）
.pixi\envs\default\python.exe -m pip install --no-index --find-links wheels PyMySQL
```

`requirements.txt` 与 `pixi.toml` 目前只声明了 `SQLAlchemy`，不包含上述第三方驱动；驱动属于现场按数据库类型单独安装的部署依赖。

对接时还要注意：

- 表通过 SQLAlchemy 反射读取的是**连接用户的默认 schema**；如果表在非默认 schema 下，需要在 URL/驱动参数中指定默认 schema，或修改 `SqlPollingSource` 增加 schema 配置。
- `cut_col` 必须是整数且单调递增，程序按 `cut_col > 本地最大刀号` 增量读取。
- URL 中的用户名/密码若含 `@`、`:`、`/` 等特殊字符，需要按 URL 规则做百分号编码。
- `time_col` 建议返回 `YYYY-MM-DD HH:MM:SS`；`datetime` 与字符串都支持，字符串会截断到 19 位。
- `support_col` 按 `{i}` 展开为 1..`n_supports` 的支架列名，列数必须与 `[face] n_supports` 一致。
- `sim.bat` 固定写 `var/sim_remote.db`，与 `[source].url` 解耦，不会误写现场库。

### 1.9 打包（开发包 / 现场部署包）

项目根目录提供两个双击脚本，使用 Windows 自带的 `robocopy` 与 PowerShell `Compress-Archive`，无需安装额外打包工具：

| 脚本                 | 用途       | 包含                                                     | 排除                                                                        | 输出                                       |
| -------------------- | ---------- | -------------------------------------------------------- | --------------------------------------------------------------------------- | ------------------------------------------ |
| `package-dev.bat`    | 开发源码包 | 源码、`web/dist`、配置、文档、测试                       | `.pixi/`、`.venv/`、`web/node_modules/`、`var/`、`packages/`、`PB_HGB/shuju/`、`PB_HGB/models/*.joblib`、缓存、`*.pyc` | `packages/yyzj-dev-YYYYMMDD-HHMMSS.zip`    |
| `package-deploy.bat` | 现场部署包 | 源码、`web/dist`、**`.pixi/` 完整运行环境（含 `.pyc`）** | `.venv/`、`web/node_modules/`、`var/`、`packages/`、`PB_HGB/shuju/`、`PB_HGB/models/*.joblib`、缓存                    | `packages/yyzj-deploy-YYYYMMDD-HHMMSS.zip` |

两个脚本都会额外排除 `.venv/`、`.pytest_cache/`、`.reasonix/`、`.git/`；开发包还会排除 `*.pyc`。部署包**不排除 `.pixi` 内的任何文件**，避免破坏自带解释器。

使用方式：

```bat
package-dev.bat
package-deploy.bat
```

- 输出目录统一为项目根目录下的 `packages/`，不会重复打包自身。
- 脚本先把文件复制到 `%TEMP%` 下的临时目录，再压缩为 zip；部署包包含约 2 GB 的 `.pixi/`，需要预留足够磁盘空间，压缩可能需要几分钟。
- 现场部署包解压后直接运行 `check.bat`，首次使用再运行 `bootstrap.bat`；不需要安装 Python 或 pixi。
- 开发源码包解压后按 1.6 节选择 `pixi install` 或 `pip install -r requirements.txt`，前端按 1.6.4 节安装依赖。

---

### 1.10 算法包独立开发

四个算法都可以在各自目录下单独搭建环境、运行自己的脚本，不依赖主服务进程：

| 目录 | 独立环境 | 独立脚本 |
| --- | --- | --- |
| `RF_LSTM/` | `pixi install` 或 `pip install -r requirements.txt` | `pixi run` / `python main.py`（支持 `--fast` / `--demo`） |
| `LightGBM/` | 同上 | `pixi run` / `python main.py` |
| `PINN/` | 同上（会安装 PyTorch） | `pixi run` / `python main.py` |
| `PB_HGB/` | 同上 | `pixi run` / `python main.py`（支持 `--fast` / `--demo`） |

每个目录都包含 `pixi.toml`、`requirements.txt` 和带 `if __name__ == "__main__"` 的独立脚本；
算法与平台之间的唯一契约是 `plugin.py`，新增算法步骤见 [`docs/算法接入指南.md`](docs/算法接入指南.md)。

---

### 1.11 运行日志与卡顿排查

服务进程和训练器都会同时输出到控制台和 `var/logs/` 下的轮转文件（单文件 8 MB，保留 5 份）：

| 文件 | 进程 | 主要内容 |
| --- | --- | --- |
| `var/logs/serve.log` | `serve.bat` | WebSocket 连接、数据源拉取、每刀处理分段耗时、模型热加载、慢请求、事件循环阻塞 |
| `var/logs/trainer.log` | `trainer.bat` | 训练触发、各阶段耗时、心跳、异常堆栈 |

每行带毫秒时间戳与线程名，例如：

```text
2026-11-10 10:56:01.123 INFO    [asyncio_0] yyzj.service: 第 423 刀处理完成（sim / auto_approved）：质检 3 ms，入库 6 ms，评分 1 ms，预测 218 ms，合计 231 ms，推送 3 条
```

排查“大多数时间正常、偶尔卡一段时间后集中推送”时，按以下顺序看：

1. `数据源拉取到 N 刀 ... 拉取用时 X ms`：`X` 突然到秒级/分钟级，说明对方库连接或网络阻塞；紧接着出现多刀连续处理，就是“卡住后集中推送”的直接原因。
2. `第 N 刀处理完成 ...`：看是质检、入库、评分还是预测某一段变慢；`预测` 段对应模型推理。
3. `事件循环被阻塞 X ms` / `慢请求` / `WebSocket 推送耗时`：分别对应同步代码阻塞、HTTP 接口慢、单个大屏客户端收得慢，可据此区分服务端与客户端/网络问题。
4. 把 `serve.log` 与 `trainer.log` 按时间对齐：若卡顿紧跟在训练器“开始……训练”之后，说明重训练与在线推理在争抢 CPU/GIL。

默认 INFO；需要更细的线程与缓存信息时，启动前设置环境变量 `YYZJ_LOG_LEVEL=DEBUG`（或在 `.bat` 里加一行 `set YYZJ_LOG_LEVEL=DEBUG`）。
日志目录随 `var/` 一起被 `reset.bat` 清空，不会进入仓库。

---

### 1.12 多工作面与 OPC UA 接入（当前版本）

**配置结构**：

```text
config.toml                 # 全局配置：[app]/[paths]/[algorithm]/[train]/...
configs/faces/              # 一个工作面一个 TOML profile
  alz.toml
  alz_mock.toml
var/faces/<face_id>/        # 每个面独立的 DB、模型、日志、识别状态
```

- 工作面 profile 目录可用 `--faces-dir` 或 `YYZJ_FACES_DIR` 指定；
- 新增工作面 = 新增一个 `.toml`，不需要改代码或全局 `config.toml`；
- 没有 `configs/faces/*.toml` 时回退旧单工作面 `[face]` 模式；
- 示例见 `configs/faces.example/`，复制到 `configs/faces/` 后生效；
- 旧单工作面 `var/` 可执行 `python run.py migrate-faces` 迁移到 `var/faces/<旧face>/`。

**数据源**：

| `source.type` | 用途 |
| --- | --- |
| `opcua` | 现场实时主路径；本地 mock 也走这条 |
| `xlsx` | 标准逐刀表回放/过渡 |

`source.type = "sql"` 已移除；旧的 `sim_remote.db` 不再写入。

**OPC UA mock**：

```bat
sim.bat --face alz_mock
serve.bat
```

`sim` 启动 OPC UA mock 服务器，`serve` 内置 `OpcUaCutSource` 采集并调用内置切刀识别内核；候选刀直接进入 `Service.ingest_cut`，前端/数据库/训练数据同步更新。

`sim` 支持三种场景：

| `--scenario` | 数据 | 用途 |
| --- | --- | --- |
| `normal` | 合成压力随机游走 | 演示连接、前端刷新；不保证触发候选刀 |
| `faulty` | 合成压力 + 周期异常值 | 演示质检/异常处理 |
| `replay` | 回放 profile 的 `history_xlsx` 逐刀快照 | 用真实历史压力验证“OPC → 识别 → 入库/推送”链路 |

`replay` 示例（40109，172 台）：

```bat
copy configs\faces.example\40109_mock.toml configs\faces\40109_mock.toml
rem bootstrap 每次训练一个算法；示例 profile 启用了三个，需要各跑一次
bootstrap.bat --face 40109_mock --algorithm LightGBM
bootstrap.bat --face 40109_mock --algorithm PB_HGB
bootstrap.bat --face 40109_mock --algorithm RF_LSTM
sim.bat --face 40109_mock --scenario replay
serve.bat
```

> `replay` 把逐刀表每个快照当作一个判断周期，时间是压缩的，只用于链路验收，
> 不能用于评估真实进刀时刻或模型精度。40109 示例复用 221 台切刀模型，现场
> 必须换成 172 台专用模型。
>
> 完整的部署前 mock 验收步骤、检查项和常见问题见
> [`docs/现场部署前Mock验收.md`](docs/现场部署前Mock验收.md)。

**前端**：顶栏增加工作面选择器；所有 API 自动带 `face` 参数，WebSocket 使用 `/ws/realtime?face=<id>`；切换工作面会清空当前缓存并重连。

**训练器**：

```bat
python run.py trainer                 # 遍历所有工作面
python run.py trainer --face alz      # 只处理一个面
python run.py trainer bootstrap --all # 所有面 bootstrap
```

**模型**：

- OPC 实时数据更新主项目的预测模型训练数据（RF_LSTM/LightGBM/PB_HGB）；
- 新工作面没有可用预测模型时，大屏会显示算法不可用，需先 bootstrap/trainer；
- 切刀识别模型（ExtraTrees）是独立的，需单独维护/重训；
- 现场数据未到位前，不要调低阈值或改判定规则。

---

## 2. 技术思路

### 2.1 进程与数据流

```
[sim 仿真生成器] ──写──► var/sim_remote.db（仿对方宽表）   ◄── 现场换真实库，只改 config.toml [source]
                                │ 增量轮询 WHERE 相对刀数 > 水位线
        ┌────────────── serve：FastAPI + uvicorn ──────────────┐
 大屏 ◄WS┤ 接入 → 质检 → 入库(待审/自动通过) → 评分上次预测      │
 大屏 ◄HTTP┤ → 预测下一刀 → 推送；并托管 web/                    │
        └──────▲──────────────────────────────┬──────────────┘
               │ 热加载 active 版本             │ 训练请求 / 运行时设置
        var/models/vNNNN/  ◄──写── [trainer 训练器] ──读── var/yyzj.db（只吃审核通过的刀）
```

- 三个进程只通过本地库 `var/yyzj.db`（SQLite WAL）和模型目录 `var/models/` 交换数据，不互相调用。
- 采集轮询 IO 很轻，作为 `serve` 的后台任务运行，新数据可直接推给大屏。
- 训练和推理共用 `RF_LSTM/features.py`，保证特征口径一致。

### 2.2 40109 数据特征

- 宽表 `datas/40109总推进距离矿压数据.xlsx`：`相对刀数, 推进距离/m, 进刀时间, 1#..172#`；`datas/40109总推进距离矿压数据集.xlsx` 是其展开形式，各算法的 `main.py` 统一读取这份长表。
- 割一刀间隔中位约 1.25 h、均值约 2.5 h。
- 异常比例：`-1` 约 2.1%，0–5 MPa（移架/未初撑）约 1.9%，与上一刀完全相同（疑似卡死）约 1.7%，历史最大约 52.1 MPa。
- 有效值均值 32.4 MPa、标准差 5.3，P5/P50/P95 = 26.8/31.8/41.8；工作面两端支架偏低（约 25 MPa）。
- 全工作面每刀均值在 26.6–37.7 MPa 之间，滞后 1 刀自相关 0.64；约 13–15 刀（11–13 m）出现一次回升，对应周期来压。
- 单支架相邻两刀相关仅 0.39，单点可预测性有限；因此新模型必须跑赢“沿用上一刀”基线，而不是只看自身 MAE。
- 按历史分布约三成读数超过 35 MPa，所以预警/危险阈值做成可配置项，现场按矿上标准确认。

### 2.3 预测任务与模型

系统注册四个可切换的算法，预测面板可勾选 1 个或同时勾选多个：

| 缩写      | 中文名称                             | 代码位置                                               |
| --------- | ------------------------------------ | ------------------------------------------------------ |
| `RF_LSTM` | 随机森林–长短期记忆网络堆叠集成回归模型 | `RF_LSTM/models.py`（`Ensemble`）+ `RF_LSTM/features.py` |
| `LightGBM`| 轻量级梯度提升树                     | `LightGBM/main.py` + `LightGBM/adapter.py`              |
| `PINN`    | 物理信息神经网络                     | `PINN/main.py` + `PINN/adapter.py`           |
| `PB_HGB`  | 物理基线+HGB 修正模型                | `PB_HGB/models.py` + `PB_HGB/features.py`               |

算法注册表与统一推理协议见 `yyzj/core/algorithms.py`（`ALGORITHMS` / `DEFAULT_MAIN` / `Predictor`），具体实现由各目录的 `plugin.py` 提供；新增算法的完整步骤见 [`docs/算法接入指南.md`](docs/算法接入指南.md)。

算法是否启用由 `config.toml [algorithm]` 控制（四个开关，默认都 `true`）。禁用的算法不加载模型、不进入大屏勾选列表，`POST /predict` 与 `POST /train` 也会返回“算法未启用”；`GET /models?algorithm=` 仍可查看它的历史版本。改完重启 `serve` / `trainer` 生效。

**RF_LSTM**

- **目标**：已知第 t 刀及之前，预测每个支架第 t+1 刀压力（horizon=1）。对外接口、WebSocket 和大屏只承诺一步。
- **清洗**：`-1`、NaN、低于 5 MPa（移架/未初撑）、高于 60 MPa 视为无效（NaN）；不作训练目标。作为特征时用本支架最近一次有效值填充，最初用支架均值。
- **审核影响**：审核剔除的支架按无效处理；被驳回的刀整行按无效处理，但保留时间位置，避免特征窗口错位。
- **特征**（只用过去）：本支架过去 `lags=5` 刀；左右各 2 个支架当前刀与上一刀；近 5 刀均值/标准差；近 5 刀有效数；全工作面当前刀均值及相对近 20 刀均值的偏离（来压状态）；支架位置；进刀时间间隔。
- **模型**：RF 使用上述表格特征；LSTM 按“同一支架沿时间长度 5”的序列建模，通道为本支架、左右邻支架、全工作面均值、有效标记，172 个支架共享一个模型。
- **融合**：RF、LSTM、“沿用上一刀”三路预测做线性融合，在内部验证段（训练段最后 15%）上拟合；之后 RF 在全部训练段重训，LSTM 微调 `refit_epochs=2` 轮。**融合结构保持不变**，已知的系数不稳定问题记录在 `TODO.md` 第 1 条。
- **评估**：MAE、RMSE、相对误差 <10%/<20% 占比，并与“沿用上一刀”基线对比；离线 CDF 图存入版本目录。
- **版本包**：`var/models/vNNNN/` 包含 `rf.joblib`、`lstm.keras`、`meta.json`（融合系数、缩放参数、特征配置、指标）与 `cdf.png`。
- **多步预测**：`predict_next(horizon=2..5)` 仅作内部研究，不作为对外契约。预测第 t+2 刀时，第 t+1 刀 172 个支架值全部是模型生成的，`face`、`face_dev`、邻支架等强特征也随之变成预测值；在单支架相邻两刀相关仅 0.39 的前提下，h≥3 会向工作面均值收敛，误差只增不减。多步误差增长评估见 `python -m RF_LSTM.horizon_eval`（或 `pixi run eval-horizon`）。
- **与旧研究脚本的区别**：当前实现只使用过去信息；旧研究脚本使用“距离后 1/2 段”等含未来信息的特征、LSTM 沿支架方向拼接、并把 `-1` 当真实压力，已从仓库移除。RF_LSTM 的训练/推理共用 `RF_LSTM/features.py`。

**LightGBM（轻量级梯度提升树）**

- **数据与特征**：把本地库 `cuts` 展开成「推进距离 × 工作面长度 × 压力」长表，按支架构造 30 刀滞后、差分、滚动统计和同断面邻支架空间特征，共 61 维。
- **模型**：LightGBM 点回归 + 0.1/0.9 分位回归 + CQR 校准；输出下一刀 172 个支架及 80% 区间。
- **训练**：`python run.py trainer bootstrap --algorithm LightGBM` 首次训练；之后由训练器按新增审核通过刀数触发重训，版本包为 `point.joblib / low.joblib / high.joblib / meta.json`。
- **与 RF_LSTM 的区别**：LightGBM 只使用审核通过的刀训练，预测时使用除已作废外的全部历史刀；没有预训练权重，首次启动会训练初始版本。

**PINN（物理信息神经网络）**

- **数据与特征**：把 `cuts` 还原为 0.865 m × 1.75 m 的推进/工作面网格，取最近 8 个断面 × 5 个支架位置窗口 + 9 个工程特征，预测下一断面压力。
- **模型**：3 个 Modified-MLP 集成，带扩散方程 PDE 残差约束；区间由 conformal/ACI 校准。
- **版本**：`python run.py trainer bootstrap --algorithm PINN` 会把 `PINN/artifacts/cache` 中的 3 个预训练成员和当前历史拟合的 scaler 导入为一个平台版本；当前不支持在平台内重训 PINN，重训请使用 `PINN/main.py --mode train`。
- **与 RF_LSTM 的区别**：PINN 是网格输入，推理时边缘 2 列不参与窗口，平台用最近列补齐到 172 个支架；版本包为 `member_*.pt / scaler.joblib / meta.json`。

**PB_HGB（物理基线+HGB 修正模型）**

- **数据与特征**：`cuts` 清洗后按「刀 × 支架」展开；物理基线用每台支架历史压力的 EWMA（半衰期 22 刀，约一个来压周期）外推到下一刀，HGB 只拟合「实测 − 基线」的残差；另用 0.1/0.9 分位回归 + 共形校准给出 80% 区间。
- **模型**：`HistGradientBoostingRegressor` 点回归 + 两个分位回归，训练与推理共用 `PB_HGB/features.py`；输入只使用当前及以前各刀，无效读数按邻域/支架均值填充。
- **训练**：`python run.py trainer bootstrap --algorithm PB_HGB` 首次训练；之后由训练器按新增审核通过刀数触发重训，版本包为 `hgb.joblib / low.joblib / high.joblib / meta.json`。HGB 不支持增量学习，`finetune` 与 `full` 都从头训练。
- **与 RF_LSTM 的区别**：只使用审核通过的刀训练；显式建模物理基线，HGB 学残差而不是压力绝对值；`PB_HGB/` 仍保留 `zhijia_5min.py`、`zhijia_forecast.py` 等独立研究脚本。
### 2.4 数据接入与仿真

- `yyzj/ingest/sources.py` 的 `SqlPollingSource` 按 `cut_col > 本地最大刀号` 增量读取，水位线就是本地库该工作面的最大刀号。
- 字段映射在 `config.toml [source]`：表名、刀号列、推进距离列、时间列、支架列模板 `{i}#`；换库只改 URL 与映射。
- 每刀数据带 `source` 标记：`real` 历史导入、`sim` 仿真、`remote` 现场。对接现场前用 `reset.bat` 删除整个 `var/`，再重新 `bootstrap`；`trainer.core.purge_sim` 保留为可编程接口（只删 `sim` 数据并回退到非仿真版本），不再作为命令行入口。
- 仿真器参数从 40109 历史统计拟合，不写死：保留两端偏低形态；整体因子做 AR(1) 平滑 + 周期来压脉冲；相邻支架空间噪声 + 单点时间噪声，校准到单支架滞后 1 刀相关约 0.4；按实测比例注入 `-1`、0–5 MPa、卡死值。
- `sim.bat --scenario faulty` 会提高异常比例并注入整支架失效、突跳，用于演示审核流程。
- 仿真器固定写 `var/sim_remote.db`，与 `[source].url` 解耦，不会写到现场库；节奏、场景、种子分别用 `--interval` / `--scenario` / `--seed` 控制。

### 2.5 数据检查与人工处理

> 界面用词以 `docs/界面术语表.md` 为准：数据检查 / 待处理 / 已确认 / 自动放行 / 已作废 / 忽略支架。
> 代码、数据库字段与 API 参数仍保留 `qc`、`pending`、`excluded` 等内部名称，不影响现有接口。

审核单位是一刀（172 个支架一批）。数据检查规则分两类：**拦截**（整刀转待处理）与**自动忽略**（只影响命中支架，整刀照常入库）。

| 规则         | 处理     | 说明（阈值默认值见 `yyzj/config.py` 的 `ReviewCfg`，可在 `config.toml [review]` 覆盖） |
| ------------ | -------- | -------------------------------------------------------------------------------------- |
| `invalid`    | 拦截     | `-1`/空值占比超过 `max_invalid_ratio`（8%）                                            |
| `over_range` | 拦截     | 超出 `[invalid_value, max_valid_mpa]` 的值数量超过 `max_over_range`（8 个）            |
| `order`      | 拦截     | 刀号重复、推进距离或进刀时间倒退                                                       |
| `shape`      | 拦截     | 支架数与工作面不一致                                                                   |
| `stuck`      | 自动忽略 | 同一支架连续 `stuck_cuts`（3）刀读数不变 → 该支架本刀视为无效                          |
| `jump`       | 自动忽略 | 与上一刀相比变化超过 `jump_mpa`（15 MPa） → 该支架本刀视为无效                         |

- 自动忽略的支架占比超过 `max_excluded_ratio`（15%）时升级为拦截（`excluded`），避免半刀传感器同时坏死却整刀入训。
- **软升级线** `upgrade_excluded_ratio`（默认 8%）：忽略占比在 8%–15% 之间时，`quality.py` 仍判 `ok`，但 hybrid 会把整刀转待处理。
- **确定性抽样** `sample_rate`（默认 0.04）：正常刀按 `cut_no` 的哈希抽一部分进待处理，用于发现规则未覆盖的异常；同一刀重放/补数结论一致。设 0 关闭抽样，设 1 全部进待处理。
- **评分后升级**：连续 `REGRESS_RUN=2` 刀实测 MAE 高于“沿用上一刀”基线时，若 `escalate_on_regression=true`，当刀自动转待处理；单支架预测偏差 `≥ dev_mpa`（默认 4.0 MPa）的个数 `≥ dev_supports`（默认 12）时也转待处理。两项都需要评分后回写状态，不改变 `cuts.status` 取值。
- 待处理原因写入 `cuts.qc.review_reason`：拦截规则名 / `manual` / `excluded_ratio` / `sampled` / `regression` / `deviation`。界面显示为“数据异常 / 人工复核（全部）/ 失效支架过多 / 定期抽检 / 模型误差偏高 / 预测与实际不符”。
- **`hybrid`（默认）**：数据正常的刀自动放行（`auto_approved`），触发拦截规则的刀进入待处理（`pending`）。
- **`manual`**：全部人工确认；仅用于现场验收期或对模型可信度存疑的阶段。
- **`auto` 不再是运行模式**；历史导入的刀仍以 `auto_approved` 入库，但那是一次性数据导入，不是运行策略。
- 数据使用规则：训练只使用 `approved` / `auto_approved` 的刀，被忽略支架视为无效；实时预测使用除 `rejected` 外的全部数据（待处理也参与推理，保证实时性）；`-1` 等无效值在任何模式下都由清洗屏蔽。
- 审核操作：确认、忽略部分支架后确认、作废、批量确认、批量作废；已确认的刀事后也可作废。
- 待处理积压超过 `pending_block_alert`（默认 50 刀）时，大屏顶栏常亮告警并写 `events`；积压期间训练只吃已确认/自动放行的数据，模型会停在某个时间点——这是“宁可模型旧，不可模型脏”的设计行为，不自动降级为 `auto`，但必须让人看见。

### 2.6 模型上线（冠军/挑战者）

- **触发**：自上一版本训练截止刀号之后，新增 `train_every_n_cuts`（默认 30）刀审核通过数据 → 增量训练；距上次非 rejected 的全量训练超过 `full_retrain_hours`（24 h）→ 全量训练；也可在大屏或 `POST /train` 手动触发。数据不足或训练异常只记录并继续轮询，守护进程不退出。
- **训练方式**：`finetune` 在最近 `train_window_cuts` 刀上重训 RF（RF 不支持增量），LSTM 在当前权重上微调 `finetune_epochs` 轮；`full` 全部从头训练并重新拟合融合系数。
- **验证**：固定使用最近 `holdout_cuts`（30）刀连续段，训练只用其之前的数据；该窗口必须整段落在当前 active 版本训练截止之后，否则报“等待新数据”。
- **通过条件**：`challenger_mae <= champion_mae × (1 + promote_tolerance=2%)` **且** `challenger_mae <= persistence_mae × (1 - baseline_margin=3%)`。
- **状态机**：`rejected`（未通过，只记数据库，不写模型目录）/ `candidate`（第一轮通过，等待第二轮）/ `active`（第二轮仍通过）。`auto_promote=true` 时自动走到 `active`，否则停在 `candidate` 等大屏确认；同一冠军 + 同一训练方式连续 `promote_min_rounds=2` 轮通过才上线，冠军变更或任一轮失败即清零。
- **回归告警**：连续 2 刀实测 MAE 高于“沿用上一刀”基线时推送 level 1 告警，**不自动回滚**；`escalate_on_regression=true` 时当刀还会自动转待处理。
- **训练器心跳**：空闲时每 10 分钟打印一行日志（active 版本、训练截止刀号、新增已确认/自动放行刀数、待处理数），用于发现“训练静默停摆”。
- **训练陈旧度**：`/status` 的 `model` 字段返回 `age_hours`（距上次训练小时数）与 `behind_cuts`（最新刀号 - 训练截止刀号）；大屏顶栏显示“X 前 · 落后 N 刀”，>48 h/60 刀黄色，>7 天/150 刀红色。
- **版本与回滚**：任何非 rejected 历史版本都可在大屏一键上线；服务检测到 active 变化后热加载，无需重启。`prune_versions` 保留最近 20 个版本 + 所有非仿真版本 + active 版本，其余只删模型文件，保留 `meta.json`；已清理版本不能再上线。
- **版本号**：全局 `vNNNN` 递增；未通过版本只消耗版本号、不生成目录，因此目录编号可能跳号。

---

## 3. 代码结构

```
config.toml                部署配置（见第 4 节）
datas/                     40109 历史宽表
TODO.md                    已知问题与待办
docs/                      术语文档与算法接入指南
packages/                  打包输出（package-dev.bat / package-deploy.bat 生成）
scripts/                   .bat 启动器（launch.py）与打包脚本（package.py）
RF_LSTM/                   算法：随机森林–长短期记忆网络堆叠集成回归模型
  features.py              特征工程（训练与推理共用）
  models.py                RF + LSTM + 线性融合，训练/微调/推理
  bundle.py                版本包读写：rf.joblib / lstm.keras / meta.json
  horizon_eval.py          多步误差增长离线评估（研究用）
LightGBM/                   算法：轻量级梯度提升树
  main.py                  原研究脚本（数据读取、特征、训练、评估）
  adapter.py               平台适配：cuts→长表特征、训练/评估、下一刀推理
  bundle.py                版本包读写：point/low/high.joblib + meta.json
PINN/                       算法：物理信息神经网络
  main.py                  原单文件训练/预测/评估脚本
  adapter.py               平台适配：cuts→网格、预训练导入、下一刀推理
  bundle.py                版本包读写：member_*.pt + scaler.joblib + meta.json
  artifacts/cache/         3 个预训练成员与评估缓存
PB_HGB/                    算法：物理基线+HGB 修正模型
  features.py              物理基线（EWMA）+ 修正特征（训练与推理共用）
  models.py                残差 HGB + 分位回归 + 共形校准
  plugin.py                统一算法接口（训练器/服务调用）
  predictor.py             下一刀与多步曲面推理
  bundle.py                版本包读写：hgb/low/high.joblib + meta.json
  main.py                  独立训练/评估脚本（支持 --fast / --demo）
  README.md                算法说明
  zhijia_5min.py           5 分钟头：压力预测、80% 区间、移架预警
  zhijia_forecast.py       前方压力水平 + 监测系统 Excel 读取
  models/                  实验一参数与权重（*.joblib 未纳入 git）
  shuju/                   现场导出的 5 分钟 Excel（未纳入 git；与 models/ 是兄弟目录）
  __init__.py
yyzj/
  config.py                读取 config.toml + 全部参数的默认值
  core/
    algorithms.py          算法注册表 + 统一推理协议（Predictor）+ RF_LSTM 适配器
    data.py                按刀宽表读取、清洗、矩阵化
    quality.py             单刀质检规则
    evaluate.py            MAE/RMSE/覆盖率指标与 CDF 图
    bundle.py              版本包工具（可用性判断、清理、算法识别）
  storage/db.py            本地库：cuts / model_versions / predictions / settings / train_requests / events
  ingest/sources.py        数据源抽象 SqlPollingSource（换库只改 URL 与字段映射）
  ingest/simulator.py      仿真生成器（按 40109 统计特征 + 异常注入）
  trainer/core.py          bootstrap、冠军/挑战者训练迭代、版本清理、清除仿真数据
  trainer/__main__.py      CLI：bootstrap / daemon / once
  server/app.py            FastAPI 路由 + WebSocket + 静态托管
  server/service.py        业务流水线：接入→质检→入库→评分→预测→推送
  server/hub.py            WebSocket 连接管理与背压
  server/__main__.py       CLI：--host / --port / --no-ingest
web/                        Vite + Vue3 + Element Plus 大屏，构建产物 dist/ 由 serve 托管
  src/store/modules/screen.ts   实时状态中心
  src/views/dashboard/          顶栏、液压支架立柱压力实测/预测、工作面压力分布 3D 颜色映射、数据审核/预警抽屉、模型管理、历史数据抽屉
tests/                     pytest：配置、核心算法、端到端流水线
var/                       运行期数据（不入库）：yyzj.db、sim_remote.db、models/vNNNN/
```

代码不读取 `var/` 以外的任何全局路径；所有相对路径都以 `config.toml` 所在目录为基准解析。

---

## 4. 配置参数在哪改

参数分两处：**`config.toml`（部署参数，现场要改）** 与 **`yyzj/config.py`（算法默认值，一般不碰）**。
`config.toml` 里没写的项自动取 `yyzj/config.py` 中同名 dataclass 的默认值；键名写错时启动会打印
「未识别的配置项」警告。

### 4.1 config.toml 中的部署参数

| 项                                | 默认                          | 现场是否要改           | 作用 / 消费位置                                                                               |
| --------------------------------- | ----------------------------- | ---------------------- | --------------------------------------------------------------------------------------------- |
| `[face] id`                       | `40109`                       | 换工作面时改           | 工作面标识，作为 `cuts.face_id`、`model_versions.face_id`                                     |
| `[face] n_supports`               | `172`                         | 换工作面时改           | 支架数。**必须与对方库支架列数一致**，否则整刀质检结果为 shape 不符、全部进待审               |
| `[face] step_m`                   | `0.865`                       | 换工作面时改           | 每刀推进距离，用于推算下一刀目标位置（`server/service.py`）                                   |
| `[face] history_xlsx`             | `datas/...xlsx`               | 换工作面时改           | 首次 `bootstrap` 的历史宽表与仿真器拟合来源                                                   |
| `[paths] var_dir`                 | `var`                         | 换盘时改               | 本地库与模型目录位置                                                                          |
| `[clean] invalid_value`           | `-1.0`                        | 现场传感器约定不同时改 | 无效值；也用于质检 over_range 下界                                                            |
| `[clean] min_valid_mpa`           | `5.0`                         | 按现场调整             | 低于此值视为移架/未初撑，不作训练目标与预测评分                                               |
| `[clean] max_valid_mpa`           | `60.0`                        | 按现场调整             | 超量程判定上限，同时出现在质检报错文案里                                                      |
| `[alerts] warn_mpa`               | `35.0`                        | 按矿上标准             | 预警阈值初始值；之后在大屏改，存 `settings` 表                                                |
| `[alerts] danger_mpa`             | `38.0`                        | 按矿上标准             | 危险阈值初始值；必须大于 `warn_mpa`                                                           |
| `[review] default_mode`           | `hybrid`                      | 需要默认全人工时改     | 审核模式初始值（`hybrid` / `manual`）；大屏修改后以 `settings` 表为准                         |
| `[review] max_invalid_ratio`      | `0.08`                        | 调试质检时改           | 无效读数占比超过该值，整刀拦截转待审（`core/quality.py`）                                     |
| `[review] max_over_range`         | `8`                           | 调试质检时改           | 超出 `[invalid_value, max_valid_mpa]` 的读数个数超过该值，整刀拦截转待审                      |
| `[review] stuck_cuts`             | `3`                           | 调试质检时改           | 连续 N 刀读数完全相同视为卡死，自动剔除该支架；设为 `1` 关闭                                  |
| `[review] jump_mpa`               | `15.0`                        | 调试质检时改           | 与上一刀相比突变超过该值（MPa），自动剔除该支架                                               |
| `[review] max_excluded_ratio`     | `0.15`                        | 调试质检时改           | 自动剔除支架占比超过该值，升级为整刀拦截转待审                                                |
| `[review] upgrade_excluded_ratio` | `0.08`                        | 调试审核灵敏度时改     | 剔除占比超过该软线（仍低于 15%）时，hybrid 直接转待审                                         |
| `[review] sample_rate`            | `0.04`                        | 按现场审核能力改       | 正常刀确定性抽样进待审的比例；0 关闭，1 全部抽样                                              |
| `[review] escalate_on_regression` | `true`                        | 需要静默回归时改 false | 连续多刀实测 MAE 高于基线时，当刀自动转待审                                                   |
| `[review] dev_mpa`                | `4.0`                         | 调试偏差升级时改       | 单支架预测偏差阈值（MPa）                                                                     |
| `[review] dev_supports`           | `12`                          | 调试偏差升级时改       | 偏差支架数达到该值自动转待审；0 关闭                                                          |
| `[review] pending_block_alert`    | `50`                          | 按现场审核能力改       | 待审积压告警阈值；达到后大屏标红并推送一次告警                                                |
| `[source] url`                    | `sqlite:///var/sim_remote.db` | **必改**               | 对方库连接串。`sqlite:///相对路径` 按 `config.toml` 所在目录解析；其他库写完整 SQLAlchemy URL |
| `[source] table`                  | `pressure_cuts`               | **必改**               | 对方宽表表名                                                                                  |
| `[source] cut_col`                | `相对刀数`                    | **必改**               | 刀号列名（整数、递增，作为增量水位线）                                                        |
| `[source] distance_col`           | `推进距离`                    | **必改**               | 推进距离列名（米，浮点）                                                                      |
| `[source] time_col`               | `进刀时间`                    | **必改**               | 进刀时间列名（`YYYY-MM-DD HH:MM:SS`）                                                         |
| `[source] support_col`            | `{i}#`                        | **必改（若列名不同）** | 支架列模板，`{i}` 从 1 到 `n_supports`                                                        |
| `[source] tag`                    | `sim`                         | **必改**               | 数据来源标记（`sim` / `remote`），用于区分仿真与现场数据；现场用 `remote`                     |
| `[algorithm] RF_LSTM`             | `true`                        | 停用算法时改 `false`   | 算法启用开关；禁用后不加载、不进大屏勾选列表，`/predict` 与 `/train` 返回“算法未启用”        |
| `[algorithm] LightGBM` / `PINN` / `PB_HGB` | `true` / `true` / `true` | 停用算法时改 `false`   | 新算法启用开关；同样影响大屏勾选列表与训练/预测请求                                            |
| `[pb_hgb] half_life`              | `22.0`                        | 调整物理基线时改       | PB_HGB 的 EWMA 半衰期（刀）；改后需重训 PB_HGB                                                 |
| `[pb_hgb] hgb_*`                  | `max_iter=200` 等             | 调参时改               | PB_HGB 的 HGB 超参与分位/共形参数；改后需重训                                                  |
| `[server] host`                   | `127.0.0.1`                   | 内网共享时改 `0.0.0.0` | 监听地址；非本机时会打印安全提示（无需登录，仅限内网）                                        |
| `[server] port`                   | `8000`                        | 端口冲突时改           | 大屏与 API 端口                                                                               |

### 4.2 yyzj/config.py 中的默认值（需要时把整段写回 config.toml）

改代码默认值会影响所有部署与测试；临时调整请把**同名分组**写回 `config.toml`，例如想改训练触发阈值：

```toml
[train]
train_every_n_cuts = 15
```

| 分组（`yyzj/config.py`） | 关键项                                                                                                                                                                                                                                                                                                                                                                              | 作用 / 相关位置                                                                                                                                                                                    |
| ------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `SourceCfg`              | `poll_seconds=2.0`、`batch_limit=50`                                                                                                                                                                                                                                                                                                                                                | 采集轮询间隔与单批上限（`server/app.py` 启动轮询、`ingest/sources.py`）                                                                                                                            |
| `AlgorithmCfg`           | `RF_LSTM=true`、`LightGBM=true`、`PINN=true`、`PB_HGB=true`                                                                                                                                                                                          | 算法启用开关（`core/algorithms.py`、`server/service.py`）；禁用后不加载、不进大屏勾选列表                                                                                                           |
| `PbHgbCfg`               | `half_life=22.0`、`hgb_max_iter=200`、`hgb_learning_rate=0.08`、`hgb_max_leaf_nodes=31`、`hgb_min_samples_leaf=40`、`hgb_l2=1.0`、`low_quantile=0.1`、`high_quantile=0.9`、`conformal_q=None`                                                            | PB_HGB 训练超参（`PB_HGB/models.py`）；已写入 `config.toml [pb_hgb]`，改后需重训 PB_HGB                                                                                                           |
| `SimulatorCfg`           | `url`、`interval_seconds=10`、`seed=42`、`scenario="normal"`                                                                                                                                                                                                                                                                                                                        | 仿真器默认值；**`url` 固定为 `var/sim_remote.db`，与 `[source].url` 解耦，仿真器不会写到现场库**。想改节奏/场景用命令行：`python -m yyzj.ingest.simulator --interval 5 --scenario faulty --seed 3` |
| `ReviewCfg`              | `default_mode="hybrid"`、`max_invalid_ratio=0.08`、`max_over_range=8`、`stuck_cuts=3`、`jump_mpa=15`、`max_excluded_ratio=0.15`、`upgrade_excluded_ratio=0.08`、`sample_rate=0.04`、`escalate_on_regression=true`、`dev_mpa=4.0`、`dev_supports=12`、`pending_block_alert=50`                                                                                                       | 质检阈值（`core/quality.py`）、审核风险升级（`server/service.py`）、积压告警。这些项已写入 `config.toml [review]`，可直接在文件里调                                                                |
| `TrainCfg`               | `lags=5`、`train_every_n_cuts=30`、`holdout_cuts=30`、`full_retrain_hours=24`、`auto_promote=true`、`promote_tolerance=0.02`、`promote_min_rounds=2`、`baseline_margin=0.03`、`lstm_units=32`、`lstm_epochs=30`、`finetune_epochs=3`、`refit_epochs=2`、`batch_size=256`、`rf_trees=150`、`rf_max_depth=14`、`train_window_cuts=0`、`bootstrap_holdout_ratio=0.2`、`poll_seconds=5` | 训练超参与上线策略（`trainer/core.py`）、RF_LSTM 模型结构（`RF_LSTM/models.py`）。`lags` 会随模型包保存，改它需要重训                                                                 |
| `ServerCfg`              | `allowed_origins=[]`                                                                                                                                                                                                                                                                                                                                                                | 跨域白名单，默认同源放行；前后端分离调试或大屏嵌到别站时再加                                                                                                                                       |

### 4.3 运行时设置（改在大屏，不在文件里）

以下值默认取 `config.toml` / 代码默认值；一旦在大屏修改，就以 `var/yyzj.db` 的 `settings` 表为准：

| 设置键                    | 初始来源                | 大屏位置                        |
| ------------------------- | ----------------------- | ------------------------------- |
| `review_mode`             | `[review].default_mode` | 审核抽屉（`hybrid` / `manual`） |
| `warn_mpa` / `danger_mpa` | `[alerts]`              | 顶栏「设置」→ 模型管理           |
| `train_every_n_cuts`      | `[train]`               | 顶栏「设置」→ 模型管理           |
| `auto_promote`            | `[train]`               | 顶栏「设置」→ 模型管理           |
| `algorithms`              | `[algorithm]`           | 液压面板（预测模式）勾选算法     |

**已经在大屏修改过的设置以 `settings` 表为准，改 `config.toml` 不会覆盖它们**。只有 `settings` 表中没有该键时，才使用 `config.toml` / 代码默认值；需要恢复默认时，删除对应 `settings` 行或直接在大屏改。`algorithms` 例外：它始终会被 `[algorithm]` 的启用集合过滤，禁用的算法不会因为库里的旧值重新出现在前端。

---

## 5. 大屏与接口

### 5.1 大屏

大屏地址 `http://127.0.0.1:8000/`，接口文档 `/docs`。版面为：顶栏 + 左侧 2×2 面板 + 右侧支架立柱压力数据表 + 数据审核/预警抽屉 + 模型管理设置抽屉 + 历史数据抽屉。

| 区域 | 内容                                                                                                                                           | 数据来源             |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------- | -------------------- |
| 顶栏 | 系统标题、数据源（仿真/现场）、在线版本、近 30 刀实测 MAE（含基线）、训练陈旧度（距上次训练 / 落后刀数）、实时连接开关、历史数据、待处理 N（积压时高亮）；不显示工作面编号 | 服务端               |
| 左上 | 液压支架立柱压力实测：各支架实测（实线）+ 预警/危险阈值线，支架数按实际数据长度确定                                                                                  | WebSocket 推送       |
| 右上 | 液压支架立柱压力预测：下一刀各支架预测（实线）+ 预警/危险阈值线                                                                           | WebSocket 推送       |
| 左下 | 工作面压力分布实测：默认最近 100 刀 × 实际支架数（`SURFACE_WINDOW_CUTS`），x=工作面距离、y=工作面长度、z=顶板压力，按参考图绘制 3D 颜色映射曲面（jet 色板、固定 0–60 MPa 色标、浅色坐标网格） | `/api/v1/surface`    |
| 右下 | 工作面压力分布预测：可在 RF_LSTM / LightGBM / PINN / PB_HGB 间切换，从当前刀之后连续预测，可在「10 刀 / 20 刀 / 30 刀」窗口间切换；x 轴从当前推进位置接续实测末端，已推进的距离不画预测值                                 | `/api/v1/surface?algorithm=`    |
| 右侧 | 支架立柱压力数据表：逐支架列出实测、预测和差值；可切换只看实测/只看预测/两者都看 | WebSocket 推送       |
| 抽屉 | 数据审核 + 预警信息（原右侧预警面板已合并）；模型管理与阈值设置由顶栏「设置」单独打开 | HTTP API + WebSocket |

- 顶栏在线版本旁显示训练陈旧度：`X 前 · 落后 N 刀`；超过 48 小时或 60 刀显示黄色，超过 7 天或 150 刀显示红色。多个算法时顶栏显示各自的算法名与版本，陈旧度取最陈旧的一条，悬停看各自明细。
- 液压面板（预测模式）可勾选 `RF_LSTM` / `LightGBM` / `PINN` / `PB_HGB`，支持只选 1 个或同时叠加多条预测曲线（紫 / 黄 / 青 / 绿）；选择写入 `settings.algorithms`，刷新页面保持，且与右侧支架立柱压力数据表、历史抽屉共享。
- 同时画出 ≥2 条预测曲线时，按训练留出集 MAE（`/status.algorithms[x].metrics.holdout_mae`）自动判定“最优”算法：最优曲线加粗、置顶、不透明，图例标记为 `★ 算法（最优）`，图例悬浮显示各算法 MAE 与判定依据；统计块标注算法短名。只有 1 条曲线或缺指标时不显示“最优”。
- 左侧 2×2 面板与右侧支架立柱压力数据表宽度比例为 **4:1**；压力表逐支架显示“实测 / 预测 / 差值”，并可在实测、预测、全部三种视图之间切换。
- 顶栏“历史数据”打开历史抽屉：可按刀或按推进距离查看当前刀各支架的实测/预测/偏差，下方同步显示当前刀的实测与预测曲线，并用「上一刀 / 下一刀」逐刀浏览；表格每行「查看」按钮会弹出独立对话框显示该支架的跨刀实测曲线，可导出曲线数据，不占用当前刀曲线区域；支持支架号筛选、异常过滤、排序和 CSV 导出。刀列表覆盖到服务端当前最新一刀。
- 审核列表支持表头全选、多选；可对选中行“批量确认/批量作废”，也可对全部待处理执行“全部确认/全部作废”。单条审核仍支持忽略支架、确认/作废。
- 列表因新刀推送或重新加载而刷新时，会按刀号保留已勾选行；切换筛选条件或执行批量操作后清空勾选。
- 审核列表一行是一刀（172 个支架），不是单支架；选中后在详情曲线查看 172 个支架读数。为便于不打开详情也能定位问题，“数据情况”列显示检查文案和命中数量，“已忽略支架”列显示支架号（最多 8 个，悬浮可看全部）。
- 待处理行显示原因标签：数据异常 / 人工复核（全部）/ 失效支架过多 / 定期抽检 / 模型误差偏高 / 预测与实际不符；定期抽检用蓝色标签，区别于故障。
- 点击待处理行时，只有“数据异常/失效支架过多”类原因会预填作废说明；定期抽检、模型误差类由审核人员自行填写。
- 审核“通过”前弹出警告框（确认/取消），确认后才把审核后的数据导入训练集；60 s 无操作自动收起抽屉。
- 模型管理由顶栏「设置」打开，支持版本列表与指标、上线/回滚、手动增量/全量训练、自动上线开关、告警阈值。
- 无需登录：审核、改设置、上线模型、触发训练均可直接操作；服务只应部署在内网。
- 工作面压力分布（实测）是**由支架压力估算的压力场**，不是独立的 3D 实测数据；使用最近 100 刀的实际支架数矩阵，无效读数按两侧最近有效值线性插值，避免曲面出现 0 值深坑。预测面板按所选算法绘制从当前刀之后连续 N 刀的递推曲面（N 可选 10/20/30，算法可选 RF_LSTM / LightGBM / PINN / PB_HGB），从当前推进位置接续实测，不覆盖已推进距离。
- 前端开发与组件说明见 [`web/README.md`](web/README.md)。

### 5.2 HTTP API

前缀 `/api/v1`，无需鉴权。

| 方法 路径                                        | 说明                                                                                                                                                      |
| ------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------- |
| `GET /healthz`                                   | 存活检查                                                                                                                                                  |
| `GET /status`                                    | 工作面、支架数、最新刀、当前模型（含 `age_hours` / `behind_cuts`）、`algorithms`（每个算法的版本/陈旧度）、近 30 刀实测 MAE（含基线）、待处理数、`pending_backlog` / `pending_threshold`、数据源 |
| `POST /predict?algorithm=RF_LSTM\|LightGBM\|PINN\|PB_HGB` | `{supports?, history?:[{values:[172]}...]}`；不传 history 用库中最新数据，固定预测下一刀。`history` 支持 `RF_LSTM` / `PB_HGB`；LightGBM/PINN/PB_HGB 额外返回 80% 区间 |
| `GET /predict/latest`                            | 新刀到达时预先算好的下一刀预测；`series` 为每个算法的 172 值，`missing` 记录未产出曲线的算法及原因，顶层 `values` 取主算法 |
| `GET /cuts?from_cut=&to_cut=&limit=`             | 历史刀（含审核状态）                                                                                                                                      |
| `GET /cuts/latest`                               | 最新一刀                                                                                                                                                  |
| `GET /history/cuts`                              | 历史刀列表（不含各支架读数；默认最多 20000 刀；详情复用 `/review/cuts/{cut_no}`）                                                                                           |
| `GET /history/supports/{support}`                | 单个支架跨刀实测压力序列（后端兼容保留，大屏已不再使用）                                                                                                  |
| `GET /surface?limit=300&algorithm=`              | 工作面压力分布：最近 N 刀实测矩阵（刀号 × 实际支架数）+ `forecast`（所选算法从当前刀之后连续 30 刀预测，前端按 10/20/30 窗口筛选；`algorithm` 可取 RF_LSTM / LightGBM / PINN / PB_HGB）                                                        |
| `GET /review/cuts?status=pending`                | 审核列表；`approved` 同时包含已确认与自动放行                                                                                                             |
| `GET /review/cuts/{cut_no}`                      | 审核详情：本刀/上一刀原始值、问题支架、预测值（`predicted_values` 主算法 + `predicted_algorithms` 按算法字典）                                            |
| `POST /review/cuts/{cut_no}/approve`             | `{exclude_supports?:[支架号], reason?}`；不传忽略列表则保留数据检查自动忽略结果                                                                           |
| `POST /review/cuts/{cut_no}/reject`              | `{reason}`                                                                                                                                                |
| `POST /review/batch-approve`                     | `{cut_nos:[...]}` 或 `{all_pending:true}`                                                                                                                 |
| `POST /review/batch-reject`                      | `{cut_nos:[...]}` 或 `{all_pending:true, reason?}`；不传 reason 时记为“批量作废”                                                                          |
| `GET /settings`，`PUT /settings`                 | `review_mode`、`auto_promote`、`train_every_n_cuts`、`warn_mpa`、`danger_mpa`、`algorithms`（至少 1 个已注册算法）                                        |
| `GET /models?algorithm=`，`POST /models/{version}/activate` | 按算法的版本列表；上线/回滚（只归档同一算法的旧 active）                                                                                        |
| `GET /train/requests`，`POST /train`             | `{mode: finetune\|full, algorithm?: RF_LSTM\|LightGBM\|PINN\|PB_HGB}` 手动训练；PINN 当前使用预训练版本，重训会返回错误提示 |

### 5.3 WebSocket `/ws/realtime`

消息统一为 `{"type": ..., "ts": ..., "data": {...}}`：

| type                                | 时机               | data                                                          |
| ----------------------------------- | ------------------ | ------------------------------------------------------------- |
| `snapshot`                          | 连接建立           | 最新刀、预测（`series` + `missing`）、状态、`algorithms`、设置、最近告警 |
| `reading`                           | 每到一刀           | `cut_no, distance_m, cut_time, values[172], status, qc`       |
| `prediction`                        | 每到一刀           | `base_cut, target_cut, target_distance_m, values[172], series[], missing{}, model_version`（顶层取主算法） |
| `evaluation`                        | 预测对应的实测到达 | `cut_no, algorithm, mae, baseline_mae, live_mae, by_algorithm{算法: {mae, baseline_mae, model_version}}` |
| `alert`                             | 超阈值/数据异常    | `level(0/1/2), source, msg`                                   |
| `review_pending` / `review_updated` | 待处理数变化       | `pending_count`，并带 `pending_backlog` / `pending_threshold` |
| `model_updated`                     | 上线新版本或热加载 | 主算法版本信息                                                |
| `algorithms_updated`                | 任一算法版本变化   | `{算法: {title, version, enabled, metrics, age_hours, behind_cuts}}` |
| `settings_updated`                  | 运行设置变化       | 完整设置                                                      |
| `train_progress`                    | 训练开始/结束      | `stage, message`                                              |
| `ping`                              | 每 30 s            | 客户端数                                                      |

- 每个客户端一个有界队列，满了丢最旧消息，慢客户端不阻塞其他客户端。
- 校验 `Origin`：同源或在 `allowed_origins` 中。
- 当前为单 uvicorn worker；多机/多 worker 时再引入 Redis pub/sub。

## 6. 数据与状态存储

| 路径                | 内容       | 说明                                                                                                                 |
| ------------------- | ---------- | -------------------------------------------------------------------------------------------------------------------- |
| `var/yyzj.db`       | 本地库     | `cuts`（每刀 172 个读数 + 状态 + 质检结果）、`model_versions`（含 `algorithm`）、`predictions`（主键含 `algorithm`）、`settings`、`train_requests`（含 `algorithm`）、`events` |
| `var/models/vNNNN/` | 版本包     | `rf.joblib`、`lstm.keras`、`meta.json`、`cdf.png` |
| `var/sim_remote.db` | 仿真对方库 | 仅验收期使用；对接现场后 `reset.bat` 一并清除                                                                        |

`model_versions.meta.json` 通过 `algorithm` 区分版本类型（旧版本没有该字段时按 `RF_LSTM` 处理，不做迁移脚本；旧值 `rf_lstm` 在打开数据库时会自动改名为 `RF_LSTM`）；`predictions` 的主键是 `(face_id, target_cut, algorithm)`。旧库在首次打开时自动重建 `predictions` 并补齐 `algorithm` 列（历史预测全部归到 `RF_LSTM`）。

`cuts.status`：`pending` 待处理 / `approved` 已确认 / `auto_approved` 自动放行 / `rejected` 已作废。
只有前三种中的通过态参与训练。

`model_versions.status`：`active` 当前在线 / `candidate` 已通过但等待下一轮确认或人工上线 / `archived` 历史版本（可回滚）/ `rejected` 未上线（只保留数据库记录，不生成模型目录）。

---

## 7. 实施结果、限制与待确认

### 7.1 已验证结果

- v0001 使用 40109 前 337 刀训练、后 85 刀测试：MAE **3.30 MPa**、RMSE 4.57 MPa，相对误差 <10% 占 61.4%、<20% 占 89.3%；“沿用上一刀”基线 MAE 3.87，支架均值基线 3.51。
- 单次训练约 30 s，推理 3 刀约 0.2 s；训练与预测分离，训练期间预测照常输出。
- 仿真数据复现了 40109 的均值/标准差、异常比例、单支架滞后 1 刀相关（约 0.39）和约 14 刀的周期来压。
- 联调覆盖：sim + serve + trainer 同时运行，新刀实时推送；数据检查、忽略支架、确认/作废、批量确认/作废、模型上线/回滚与大屏热加载均在浏览器中验证。
- 当前测试：`pixi run test` 通过；`npm run build` 与 `npm run typecheck` 通过。测试覆盖无未来信息泄漏、推理窗口一致性、清洗与数据检查规则、数据检查拦截/忽略分流、审核风险升级（定期抽检/失效支架占比/模型误差/预测偏差）、批量作废、审核流与积压标记、连续两轮上线、版本清理保留 `meta.json`、仿真统计、HTTP/WS、历史数据接口与 purge-sim，以及旧库迁移中断恢复、`created_at` 两种格式。
- 阶段 1–4 已完成；阶段 5“对接现场数据库、按现场环境部署为 Windows 服务”待实施。

> 早期门限为验证 10–20 刀、单轮通过即上线，实测几分钟内连续更替多个版本；因此改为 30 刀触发、30 刀验证、连续两轮通过、至少优于基线 3%。阈值与状态机见 2.6 节。

### 7.2 已知限制

- **融合系数不稳定**：RF/LSTM/上一刀三路线性融合的系数偶有波动；改进方向（消融实验等）记录在 `TODO.md` 第 1 条，在完成前不要靠放宽 `promote_tolerance` 让新版本通过。
- **风险升级可能放大噪声**：`escalate_on_regression=true` / `dev_supports>0` 会把模型噪声变成待处理量；若现场审核能力不足或融合稳定性未结论，可临时设 `escalate_on_regression=false`、`dev_supports=0`，仅保留失效支架占比与定期抽检。
- **多步预测不对外**：只有 horizon=1 有训练目标和验收；h2–h5 仅供离线研究，误差只增不减，不能作为产品承诺。
- **工作面压力分布是估算场**：实测曲面由支架压力沿工作面长度插值得到，不是独立的 3D 实测数据；预测曲面按所选算法（RF_LSTM / LightGBM / PINN / PB_HGB）从当前刀之后连续递推（默认 30 刀，可切换 10/20 刀），不覆盖已推进距离。
- **无鉴权**：审核、设置、训练、模型上线接口均无登录，服务只能部署在内网。
- **单 worker**：WebSocket 广播只在单 uvicorn worker 内有效；多机/多 worker 需要 Redis pub/sub。
- **版本增长**：仿真每 10 s 一刀，按 30 刀触发训练会快速生成多个版本；现场真实数据间隔以小时计，增长会慢得多。旧仿真版本由 `prune_versions` 清理，只保留 `meta.json`。

### 7.3 待现场确认

- 对方数据库类型、表结构、访问方式与只读账号；非默认 schema 的配置方式。
- 预警/危险阈值（当前默认 35 / 38 MPa）是否符合矿上标准。
- 审核操作的留痕方式（当前统一记为“大屏”，不区分审核人员）。
- 现场是否有人按速度处理审核队列（决定 `hybrid` 能否长期维持）。
- 是否存在 InSAR / 光纤 / FBG 数据源的接入计划（若有，再新增面板；工作面压力分布已用支架压力恢复）。
- 现场部署方式（Windows 服务/开机自启）与网络、磁盘、备份策略。
