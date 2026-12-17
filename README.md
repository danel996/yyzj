# 液压支架立柱压力预测系统

以工作面历史矿压数据为基础，通过 **OPC UA** 实时读取现场支架压力，识别新进刀，
预测每个支架**下一刀**的压力，并通过大屏把「现场实测」与「模型预测」放在一起展示。

**当前版本使用中心配置库 `config/yyzj.db`，不再读取任何 TOML。** 打开页面先看到工作面列表，
在 UI 内新建工作面，并按“新建工作面 → 配置 OPC → 导入历史数据 → 训练模型”完成首次部署；卡片展示后三步进度，进入工作面后是大屏，可随时返回列表。
OPC mock 是独立程序 `opcua_mock_server_40109.bat`（40109）或 `opcua_mock_server_40086.bat`（40086，数据取自现场 40108 总表），和现场 OPC 服务器一样需要提前启动；其余操作在页面内完成。

每个工作面仍使用独立业务库 `var/faces/<id>/yyzj.db`、模型版本和识别 state；
训练由 `serve` 管理的 trainer 子进程执行，不阻塞大屏。

> 文档入口：[`docs/README.md`](docs/README.md)。现场操作、演示节奏、历史入库、识别器/算法接入和界面用词分别有专文；本文保留开发与全量说明。

---

## 1. 运行方式

**现场不需要另装 Python，但需要 pixi**：交付包不含 `.pixi/`，解压后执行 `pixi install`，按
`pixi.toml`/`pixi.lock` 生成 `.pixi\envs\default\` 解释器与全部依赖；`.bat` 只调用这个解释器。
开发机直接使用仓库自带的 `.pixi/`。

### 1.1 环境

| 项       | 说明                                                                                                              |
| -------- | ----------------------------------------------------------------------------------------------------------------- |
| 解释器   | `.pixi\envs\default\python.exe`（Python 3.10.9，含 TensorFlow 2.20 / scikit-learn / FastAPI 等全部依赖）。开发机随仓库已有；现场由 `pixi install` 生成 |
| 交付包   | deploy 包约 12 MB（含单个 `.pyd` 与独立 `yyzj-machine-code.exe`），不含 `.pixi/` 与 `web/node_modules/`         |
| 操作系统 | Windows 10 / 11 64 位。运行库（vcruntime、UCRT）随 pixi 生成的 Python 环境提供                                  |
| Node.js  | 现场运行**不需要**；仅打包 deploy 包（会 `npm run build` 重建 `web/dist`，需要 Node/npm）或开发/修改前端时需要  |

**只使用 `.pixi/envs/default/python.exe`**：`.bat` 直接调用它，找不到就报错退出，不会回退到系统 `python`。
手工执行命令时请写完整路径：

```bat
.pixi\envs\default\python.exe run.py check
```

### 1.2 部署：解压交付包

1. 用 `build-packages.bat` 打出现场交付包（不含 `.pixi`）。
2. 解压到现场机器，建议放在类似 `D:\yyzj\` 的英文短路径。
3. 在解压目录执行 `pixi install`，按 `pixi.toml`/`pixi.lock` 建 Python 3.10 环境。
4. 双击 **`check.bat`**，应看到解释器为现场自建 `.pixi`、依赖齐全、授权状态有效（或具体原因）。
5. 双击 **`serve.bat`**，浏览器打开 <http://127.0.0.1:8000/>。

`web/node_modules\` 和 `var\` 不必随包携带（首次运行重建）。

**现场必须装 pixi**：交付包不含 `.pixi/`，`pixi install` 会在根目录生成
`.pixi/envs/default/python.exe`，所有 `.bat` 固定调用它。Python 必须是 3.10（Windows 64 位），
与包内预编译 `.pyd` 的 `cp310-win_amd64` ABI 匹配。

#### 现场缺 `.pixi` 目录

没执行 `pixi install` 时，`check.bat` 会报 `Bundled interpreter not found`。
处理办法是在解压目录执行 `pixi install`，不要临时装系统 Python——`.bat` 不会回退到系统解释器。

`requirements.txt` 仅在开发机上重建 `.pixi` 环境时作为版本对照，现场用不到，不随 deploy 包发布。

### 1.3 启动与首次配置

现场启动 `serve.bat`。首次配置：

1. 浏览器打开 `http://127.0.0.1:8000/`，看到**工作面列表**（首次为空）。
2. 点“新建工作面”，先选“数据源”：`40108 现场 OPC（221 架 / 每刀 1.0 m / 支架间距 1.75 m / 192.168.54.22:60020 / 60 s）`、`40086 演示（221 架 / 每刀 1.0 m / 127.0.0.1:40086 / 演示出刀间隔 10 s）`、`40109 演示（172 架 / 每刀 0.865 m / 支架间距 1.75 m / 127.0.0.1:40109 / 演示出刀间隔 30 s、采集周期自动推算为 5 s）` 或 `40180 演示（221 架 / 每刀 1.0 m / 127.0.0.1:40180 / 5 s 一刀 / 业务间隔 1 h / 标定验收）`；选择后可手工改支架数、每刀推进和支架间距。填写名称、检修时间（可关闭，关闭即 0/0 无检修窗口，mock 预设已自动关闭），并选择启用算法（默认四算法全选 RF–LSTM / LightGBM / PINN / PB–HGB）；创建后支架数、间距等几何参数不可修改。
3. 继续“配置 OPC 服务器”：预设已带出地址和范围；测试连接会抽查首/中/尾支架，并显示命名空间、数据类型、源时间和逐点结果。
4. 保存 OPC 后点顶部“重启 serve”加载工作面；这是首次部署唯一一次整机重启。
5. 按引导“导入历史数据”上传 xlsx 并点“导入并入库”；支架数必须一致，间距/步距超过容差会阻塞，缺失/重复/非单调会显示在体检结果中。历史直接写进本地库，**每个工作面只能导入一次**，xlsx 不保留副本。
6. 保存后自动打开训练对话框，但**不会立即开始训练**；选择并行/串行（默认串行）后手动点“开始训练”，训练器自动启动。所选算法全部就绪前，“进入大屏”保持禁用并显示原因；就绪后从顶部“进入大屏”进入。
7. 直接访问 `/faces/<id>` 也会经过门禁：未完成四算法训练时只显示原因和进度，不建立实时连接；条件满足后自动进入。门禁失败会显示“立即重试”，并每 5 秒自动重试。

本地 mock：先双击 `opcua_mock_server_40109.bat` 启动独立 OPC UA mock（默认 `opc.tcp://127.0.0.1:40109`、40109 172 架），
或双击 `opcua_mock_server_40086.bat` 启动 40086 演示 mock（默认 `opc.tcp://127.0.0.1:40086`、221 架，数据取自 40108 总表），
40180 标定验收使用 `opcua_mock_server_40180.bat --start-cut 801`（默认 `opc.tcp://127.0.0.1:40180`、221 架，先于 serve 回放 801–900 后暂停），
再在“配置 OPC 服务器”里填写对应地址并测试。40109 / 40086 mock 等待 serve 开始指令后才回放，40180 按 `--start-cut` 直接回放；三者相互独立、可同时运行，均不随 serve 启动或停止。
三个 mock 各自固定对应一份真实数据（40109 / 40086 / 40180，后两者取自现场 40108 总表）；40108 现场直接连真实 OPC 服务器，不需要用 mock 模拟。

OPC 未连接时，卡片会显示“连接中”，并在“更多操作 → 重连 OPC”中提供立即重试；连接类错误每 5 秒自动重连，前端在未连接时每 5 秒刷新一次状态，不需要重启 serve。

`serve.bat` 通过 `scripts/launch.py` 启动：Ctrl+C 或关窗会结束整棵 Python 进程树，
不会留下后台 `python.exe`。收到重启请求时 `serve` 优雅退出（退出码 75），启动器等待 2 秒后拉起。

### 1.4 保留的命令

| 命令 | 用途 |
| --- | --- |
| `serve.bat` | 现场主入口：服务 + 页面 + 训练器 |
| `check.bat` | 环境、依赖、配置库、工作面与前端产物自检 |
| `opcua_mock_server_40109.bat` | 独立 OPC UA mock 服务器（40109，40109）；和现场 OPC 服务器一样需提前启动 |
| `opcua_mock_server_40086.bat` | 独立 OPC UA mock 服务器（40086 演示面/40086 端口，221 架，等待 serve 开始指令，数据取自 40108 总表）；与 40109 mock 互不影响 |
| `opcua_mock_server_40180.bat` | 40180 标定验收 mock（40180 端口，221 架；`--start-cut 801` 先回放 801–900 后暂停，`demo/resume` 后 901–1000，951–1000 为停机段） |
| `scripts\accept_40180.py` | 40180 自动验收：建面、训练 LightGBM、标定 900、检查数据库/热力图/日志，30 分钟总时限 |
| `python run.py serve` | 不开守护时手工启动（不会自动重启） |
| `python run.py trainer ...` | 开发/应急 CLI；现场请用页面训练步骤 |
| `python run.py sim ...` | 独立 mock / replay CLI；不依赖 serve |

旧 `bootstrap.bat`、`reset.bat`、`trainer.bat` 已删除；
旧 `config.toml`、`configs/faces/*.toml` 不再读取。`opcua_mock_server_40109.bat`、`opcua_mock_server_40086.bat`、`opcua_mock_server_40180.bat` 作为独立测试程序保留。

> 配置与运行以 `config/yyzj.db` 和页面为准；现场步骤与页面入口的细节见
> [`docs/现场与Mock运行.md`](docs/现场与Mock运行.md)。

### 1.5 其他命令

不用批处理时，直接 `python run.py <命令>`（参数含义见 `python run.py help`）：

| 命令                                               | 说明                                                                                        |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------- |
| `python run.py test`                               | pytest（用临时 `var/` 和小模型，不影响正式数据）                                            |
| `python run.py reset`                              | 清空整个 `var/`；`reset --face <id>` 只清某个面，`reset --all` 清所有面工作区                 |
| `python run.py export`                             | 导出当前工作面全部刀为标准逐刀 xlsx；默认落盘 `var/faces/<id>/exports/`，`--out <path>` 可指定文件 |
| `python run.py trainer once --face <id> --mode full` | 立即训练指定工作面一次，不跑守护进程                                                     |
| `python run.py trainer bootstrap --face <id> --algorithm LightGBM` | 训练指定面的 LightGBM 初始版本                                            |
| `python run.py trainer recognizer --face <id>` | 按面训练切刀识别模型（候选版本，需在页面启用） |
| `python run.py trainer bootstrap --face <id> --algorithm PINN` | 按当前面历史训练 PINN 初始版本（旧 40109 预训练包仅显式迁移） |
| `python run.py trainer bootstrap --face <id> --algorithm PB_HGB` | 训练 PB_HGB（物理基线+HGB 修正）初始版本 |
| `python run.py trainer bootstrap --face <id> --trust-history` | 历史数据全部标记审核通过（仅限现场已确认数据） |
| `python run.py trainer bootstrap --face <id> --reimport` | 按刀号覆盖重导历史数据 |
| `python run.py serve --opc-mode active`            | 只连接当前工作面；切换面时停止旧 OPC 连接、启动新连接                                        |
| `python run.py sim`  | 启动 OPC UA mock：逐刀回放 40109 第 401–422 刀真实数据；启动后等待 serve 发出开始指令 |
| `python run.py eval-horizon --csv var/horizon.csv` | 多步预测误差增长评估，仅研究用，不对外                                                      |
| `python run.py web-build`                          | 构建前端（仅开发/修改前端后需要；需 Node.js，首次会自动 `npm install`）                      |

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
pixi run sim          # 启动 OPC UA mock（本地演示）
pixi run serve        # 大屏 + API，http://127.0.0.1:8000/
pixi run trainer      # 训练器守护进程
pixi run reset        # 清空 var/
pixi run web-install  # 可选：仅开发/修改前端时安装依赖
pixi run web-dev      # 可选：前端开发服务器
pixi run web-build    # 可选：仅改前端后重建 web/dist
```

需要交互式环境时：

```bash
pixi shell
python run.py check
```

注意：

- 仓库里如果已经带了 `.pixi/`，`pixi install` 会复用它，不会重复下载；只有 `.pixi/` 缺失或 `pixi.lock` 变化时才需要重建。
- 当前 `pixi.toml` 的 `platforms` 只有 `win-64`。如果要在 Linux/macOS 上用 pixi，需要先在 `pixi.toml` 的 `platforms` 中加入对应平台（如 `linux-64`、`osx-arm64`）再执行 `pixi install`。
- 前端依赖安装是**可选的**：只有开发/修改前端时才需要单独安装 Node.js 20.19+ 并执行 `pixi run web-install` 或 `npm --prefix web install`。仅改后端、训练或打包时不需要安装前端依赖，打包脚本会直接带上仓库中已有的 `web/dist`。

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

#### 1.6.4 前端开发（可选）

前端是独立的 Vite + Vue3 工程，不使用 Python 环境。**只有开发/修改前端时才需要本节**；
仅改后端或训练逻辑时不需要安装 Node.js 和前端依赖；打 deploy 包会运行 `npm run build` 重建 `web/dist`
（需要 Node/npm，见 1.9）；独立授权包与前端无关。

```bash
cd web
npm install       # 仅首次或依赖变化时
npm run dev       # http://localhost:5173，/api 与 /ws 代理到 8000
npm run build     # 产物 web/dist，由 serve 直接托管
npm run typecheck
npm run test      # Vitest：入口判定/部署进度
npm run check     # typecheck + test + build
```

Node.js 要求 20.19+；`node_modules/` 可删除，首次重新安装即可。

前端构建产物由 serve 托管，并带有固定的交付策略：`/assets/*` 长缓存、`index.html` 每次校验、
文本资源 gzip。因此 **重新构建后普通刷新即可生效，不需要强制刷新**；旧页面请求到已删除 chunk 时，
路由会提示并自动刷新一次。

> 打 deploy 包时（`scripts\package.py deploy` / `build-packages.bat`）会自动执行 `npm run build` 重建
> `web/dist`，打包机需要 Node/npm；单独调试前端时手动 `npm run build` 即可。

#### 1.6.5 开发与现场部署对照

| 场景                  | 推荐方式           | 关键命令                                                         | 说明                                                       |
| --------------------- | ------------------ | ---------------------------------------------------------------- | ---------------------------------------------------------- |
| 开发机，已有 `.pixi/` | 直接用项目环境     | `.pixi\envs\default\python.exe run.py check`                     | 最快；不需要安装 pixi，也不需要重建依赖                    |
| 开发机，首次/重建     | pixi               | `pixi install` → `pixi run serve`                                | 推荐；按 `pixi.lock` 锁定版本                              |
| 开发机，不想装 pixi   | pip + venv         | `pip install -r requirements.txt` → `python run.py serve`        | 备用方案；不要用 `.bat`                                    |
| 现场，标准部署        | 交付包 + pixi      | 解压 → `pixi install` → `check.bat` → `serve.bat` → 页面新建工作面 | 解释器由现场 `pixi install` 生成，Python 3.10（win64） |
| 现场，`.pixi` 损坏    | 重新 `pixi install` | 在解压目录执行 `pixi install`                                     | 包内预编译 `.pyd` 不变，授权照常                         |

pixi 负责现场依赖锁定与解释器生成，**现场标准启动路径是 `.bat` + 现场自建 `.pixi` 解释器**。

### 1.7 数据源：OPC UA

现场实时数据只走 OPC UA：

1. 在页面工作面的“OPC连接”步骤填现场 OPC UA 地址、命名空间、NodeId 模板、支架范围、点位和刷新周期；
2. `serve` 在后台按 `refresh_seconds` 采集，交给工作面所选的识别器（`recognizers/<id>/`，经平台层 `CutTracker` 编号）识别候选刀，
   再调用 `Service.ingest_cut` 入库并推送；
3. 本地验收先启动独立的 `opcua_mock_server_40109.bat`，页面 OPC 地址指向 `opc.tcp://127.0.0.1:40109`，走同一条 `source.type = "opcua"` 链路；
4. 历史数据由“导入历史数据”上传时直接写入该面本地库（`cuts.source = "history"`），
   训练只读库；xlsx 只是导入/导出格式，不再保留运行副本。导入完成前不产候选刀，
   避免和历史末刀撞号（见 `docs/历史数据入库.md`）。

旧 SQL 数据源（`SqlPollingSource`）和 `xlsx` 轮询源已移除；不要再配置其他
`source.type`，否则启动时会直接报错。

### 1.8 数据源检查

```bat
check.bat
```

会检查配置库、每个工作面的 `source.type=opcua`、支架范围与 `n_supports` 是否一致、
历史表/模型是否存在。OPC 地址和点位在页面配置，不需要安装数据库驱动。

### 1.9 打包（现场交付包 / 独立授权包）

**对外发给技术/现场只有两个程序包**：`deploy-yyzj-*.zip`（现场部署，需要授权才能跑业务命令）和
`issuer-yyzj-*.zip`（独立授权程序，只负责生成授权序列号，不含业务代码和 pyd）。

项目根目录只有一个双击脚本 **`build-packages.bat`**（底层 `scripts/build_packages.py`），一键完成：

1. 编译 Nuitka 单 pyd（调用 `tools/build_yYZJ_nuitka.py`；单独入口 `tools/build-yyzj-nuitka.bat`）
2. 运行 `tools/verify_deploy_gate.py` 校验授权闸门
3. 编译独立机器码 exe（`tools/build_machine_code_exe.py`，产物 `build/machine-code-exe/yyzj-machine-code.exe`，无需 Python/pixi）
4. 编译授权 exe（`tools/build_issuer_exe.py`，编译时把 `issuer/private.pem` 内嵌进 exe，并核对公私钥成对）
5. 打现场交付包 `packages/deploy-yyzj-YYYYMMDD-HHMMSS.zip`（包根带 `yyzj-machine-code.exe`）
6. 打独立授权包 `packages/issuer-yyzj-YYYYMMDD-HHMMSS.zip`
7. 打印两个 zip 的路径、大小、SHA256 和内容摘要

| 产物 | 包含 | 排除 |
| --- | --- | --- |
| `packages/deploy-yyzj-*.zip` | 单个 Nuitka `.pyd`（含 `yyzj`/`recognizers`/`algorithms`）、独立 `yyzj-machine-code.exe`（无需 Python/pixi），其余 `.py` 编成 sourceless `.pyc`、`web/dist` | `.pixi/`、`.git*`、`README.md`、`tests/`、`docs/` 中除 `现场人员.md`/`现场与Mock运行.md` 外的全部文档、根 `TODO.md`/`CLAUDE.md`/`changelog.md`/`AGENTS*.md`、所有 `node_modules/`、`web/` 下除 `dist/` 外全部、`scripts/accept_*.py` / `split_*.py` / `package.py` / `build_packages.py` / `git_package.py` / `machine_code.py`、根 `build-packages.bat` / `git-package.bat`、`requirements.txt`、`datas` 中两份原始总表（仅保留历史表与 mock 回放表）、`web/dist` 下 `.gz` 副本、根 `tools/` 与 `issuer/`、`.venv/`、`var/`、`packages/`、各算法 `package_exclude`、缓存 |
| `packages/issuer-yyzj-*.zip` | 仅 `yyzj-issuer.exe`（Nuitka 纯授权程序，内置 Python/cryptography，编译时内嵌私钥；无 bat/脚本/密钥文件/README） | 业务代码、`.pyd`、`.pixi/` 等一律不带 |

deploy 打包还会额外排除 `.venv/`、`.pytest_cache/`、`.reasonix/`、`.git/`、`__pycache__/`、
`.code-review-graph/`，以及运行时生成的 `var/`、`config/`、`packages/`、本机 Agent 工具与工作流
目录 `.claude/`、`.opencode/`、`.agents/`、`.comet/`、`.codex/`、`.dsh/`、`.omp/`、`.worktrees/`、
`.superpowers/`，本机代码索引 `.codegraph/`，并跳过外部参考目录的符号链接。
两种包都不含 `.pixi`。交付包把根 `yyzj\` 目录（含 `license.py`、`algorithms\`）整个替换成包根单个 `.pyd`，
其余 `.py` 编成同目录 sourceless `.pyc`（`.bat` 入口同步改成 `.pyc`），业务命令需要授权（由入口校验）；
独立授权包只含单个 `yyzj-issuer.exe`，解压后双击 exe，粘贴机器码回车即可生成授权序列号
（输出到屏幕并写 `serial.txt`），无需参数、无需安装 Python/pixi。
现场/测试人员自建 Python 3.10（win64）环境即可，不需要 Cython/MSVC；
其他 Python 版本与 `.pyc` 魔数及 `cp310-win_amd64` ABI 都不匹配。交付包不含 `tests\` 目录，
需在源码仓库跑 `run.py test`。
表中“配置”指 `pixi.toml`、`pixi.lock` 等随源码分发的项目配置文件；运行时生成的中心配置库在
`config/` 目录下，不会随包交付。各算法子目录下的 `.pixi/` 是开发环境，两种包都不打包。

使用方式：

```bat
build-packages.bat
```

- 可用 `build-packages.bat --reuse-exe`：机器码 exe 与授权 exe 已是最新时跳过重编，其余步骤照常执行。
- 输出目录统一为项目根目录下的 `packages/`，不会重复打包自身。
- 编译机执行 `pixi install` 即装好 Nuitka 4.4.3（`pixi.toml` 已锁定），另需安装 **Build Tools for Visual Studio**（<https://aka.ms/vs/stable/vs_BuildTools.exe>，勾选「使用 C++ 的桌面开发」工作负载，含 MSVC v143 与 Windows SDK；Nuitka 自动探测，无需 vcvars）。
- 单独编译 pyd 可运行 `tools/build-yyzj-nuitka.bat`；单独编译机器码 exe 可运行 `tools/build-machine-code-exe.bat`；单独编译授权 exe 可运行 `tools/build-issuer-exe.bat`。
- 现场部署包解压后可直接双击根目录 `yyzj-machine-code.exe` 取机器码（独立 exe，无需先 `pixi install`）；运行服务前再 `pixi install` 建 Python 3.10 环境，然后运行 `check.bat`、`serve.bat`，在页面新建工作面并按引导配置；不需要 Cython/MSVC。
- 交付包同样发给测试人员：解压后按 1.6 节优先 `pixi install`；如需另建 pip 环境，请从源码仓库取 `requirements.txt`（不随 deploy 包发布），前端按 1.6.4 节安装依赖。包内预编译授权 `.pyd` 绑定 `cp310-win_amd64`，自建环境须用 Python 3.10（Windows 64 位）；业务命令要先激活（见 `docs/现场人员.md`），测试人员无需安装 Cython/MSVC。开发/联调直接跑仓库源码即可，源码是免授权模式。
- 独立授权包按密件交给授权人员，用于按现场机器码生成授权序列号。`private.pem` 和独立授权 exe 都是机密授权凭据，持有人必须妥善保管、不得泄露或转发，也不要放进共享目录、聊天或邮件。详见 `docs/开发维护人员.md`。

**无远程仓库协同开发**：根目录 `git-package.bat` 把当前分支的已提交源码打成
`packages/git-yyzj-YYYYMMDD-HHMMSS.zip`。打包前工作区必须干净；只含 git 跟踪文件，
不含 `.git`（不携带提交历史和分支信息），也不含 `.pixi`、`var/`、`config/` 等忽略或未跟踪文件，
但会额外打入 `issuer/private.pem`。该私钥是机密授权凭据，源码包必须按密件通道传递，
不得转发或外泄。其他开发人员解压后直接改源码，把改动文件或目录压缩传回主仓库合并即可。
这个 zip 只用于开发协同，不是对外交付包；现场仍只发 deploy/issuer 包。

打包、完整性校验与 RSA 签名的完整原理见 [`docs/授权与源码保护原理.md`](docs/授权与源码保护原理.md)。

---

### 1.10 算法包独立开发

四个算法都可以在各自目录下单独搭建环境、运行自己的脚本，不依赖主服务进程：

| 目录 | 独立环境 | 独立脚本 |
| --- | --- | --- |
| `algorithms/rf_lstm/` | `pixi install` 或 `pip install -r requirements.txt` | `pixi run` / `python main.py`（支持 `--fast` / `--demo`） |
| `algorithms/lightgbm/` | 同上 | `pixi run` / `python main.py` |
| `algorithms/pinn/` | 同上（会安装 PyTorch） | `pixi run` / `python main.py` |
| `algorithms/pb_hgb/` | 同上 | `pixi run` / `python main.py`（支持 `--fast` / `--demo`） |

每个目录都包含 `pixi.toml`、`requirements.txt` 和带 `if __name__ == "__main__"` 的独立脚本。
外部研究者只需交付一个自包含的 `main.py`（单文件、不依赖 `yyzj`）；平台开发者再按
`bundle.py` / `features.py` / `plugin.py` 规范拆解集成，并在 `algorithms/registry.py` 登记。
算法与平台之间的契约是 `plugin.py` + registry，新增步骤见 [`docs/算法接入指南.md`](docs/算法接入指南.md)。

---

### 1.11 运行日志与卡顿排查

服务进程和训练器都会同时输出到控制台和 `var/logs/` 下的轮转文件（单文件 8 MB，保留 5 份）：

| 文件 | 进程 | 主要内容 |
| --- | --- | --- |
| `var/logs/serve.log` | `serve.bat` | WebSocket 连接、数据源拉取、每刀处理分段耗时、模型热加载、慢请求、事件循环阻塞 |
| `var/logs/trainer.log` | trainer 子进程 | 训练触发、各阶段耗时、心跳、异常堆栈 |

每行带毫秒时间戳与线程名，例如：

```text
2026-11-10 10:56:01.123 INFO    [asyncio_0] yyzj.service: 第 423 刀处理完成（sim / auto_approved）：质检 3 ms，入库 6 ms，评分 1 ms，预测 218 ms，合计 231 ms，推送 3 条
```

排查“大多数时间正常、偶尔卡一段时间后集中推送”时，按以下顺序看：

1. `OPC 采集 ...`：采集耗时突然到秒级/分钟级，说明 OPC UA 连接或网络阻塞；紧接着出现多刀连续处理，就是“卡住后集中推送”的直接原因。
2. `第 N 刀处理完成 ...`：看是质检、入库、评分还是预测某一段变慢；`预测` 段对应模型推理。
3. `事件循环被阻塞 X ms` / `慢请求` / `WebSocket 推送耗时`：分别对应同步代码阻塞、HTTP 接口慢、单个大屏客户端收得慢，可据此区分服务端与客户端/网络问题。
4. 把 `serve.log` 与 `trainer.log` 按时间对齐：若卡顿紧跟在训练器“开始……训练”之后，说明重训练与在线推理在争抢 CPU/GIL。

默认 INFO；需要更细的线程与缓存信息时，启动前设置环境变量 `YYZJ_LOG_LEVEL=DEBUG`（或在 `.bat` 里加一行 `set YYZJ_LOG_LEVEL=DEBUG`）。
日志目录随 `var/` 一起由 `python run.py reset` 清空，不会进入仓库。

**日志里不写项目绝对路径**：消息和异常堆栈里的项目路径一律按项目根目录截断成相对路径（`C:\Users\<账号>\Desktop\系统\var\logs\serve.log` → `var\logs\serve.log`，堆栈里是 `File "yyzj\ingest\opcua\loop.py", line 750`）。现场日志经常被截图或贴进工单，绝对路径既暴露机器目录，也让人分不清是哪份代码在跑；实现见 `yyzj/logs.py` 的 `strip_project_path` / `RelativePathFormatter`，`run.py check` 与 `run.py export` 的提示同样处理。别的盘、别的机器的路径原样保留，不会被乱改。

日志文件为 UTF-8（新建文件带 BOM），可直接用记事本、VS Code 打开；在 cmd 里用 `type` 查看前先 `chcp 65001`，否则中文会按 GBK 显示成乱码。

---

### 1.12 多工作面与 OPC UA 接入（当前版本）

**配置结构**：

```text
config/yyzj.db              # 中心配置库：全局配置、工作面、任务、进程、审计
var/faces/<face_id>/        # 每个面独立的业务库、模型版本、识别状态
var/logs/                   # serve/trainer/任务日志，行内带 face=<id>
```

- 配置库路径可用 `--config-db` 或 `YYZJ_CONFIG_DB` 指定，默认 `config/yyzj.db`；
- 新增工作面在页面完成；结构参数和 OPC 配置保存后锁定，不再扫描 TOML；
- 配置库为空时服务正常启动，页面显示“还没有工作面”；
- 新增工作面保存后需重启 `serve` 生效；删除工作面会立即停采集并从 API 隐藏；
- 不再提供旧 `var/`、旧 TOML、旧 `train_requests` 迁移；开发阶段从空库开始。

**数据源**：

`source.type` 只支持 `opcua`：

- 现场工作面指向真实 OPC UA 地址；
- mock 演示使用独立程序 `opcua_mock_server_40109.bat`，不通过 UI 启停；
- 历史数据在“导入历史数据”时一次性写入本地库，训练只读库；`history_xlsx`
  配置项仅记录最近一次导入的来源文件名，不再是运行必需文件。

旧的 `SqlPollingSource`、`xlsx` 轮询源和 `sim_remote.db` 已全部移除。

**OPC UA mock**：

```bat
opcua_mock_server_40109.bat
serve.bat
```

`opcua_mock_server_40109.bat` 无参数启动，**逐刀回放 40109 的真实数据**（原表第 401–422 刀），监听 `opc.tcp://127.0.0.1:40109`；`serve` 内置 OPC UA 采集并调用工作面所选识别器，候选刀直接进入 `Service.ingest_cut`。

- 地址空间与现场一致：`Objects/Alz液压支架/{支架号}/传感器/{点位}`，点位 BrowseName 为中文、namespace 为 2；
- 只建两个契约压力点（左前/右前）；原表只有左前一路，右前与左前相同（平台要求两个点位都在）；点位值以 `String` 暴露，并写 `SourceTimestamp`（当前墙钟时间）；
- **不生成刀号、不生成推进距离**：编号一律由项目侧的识别器与操作员锚点决定，mock 与项目完全解耦；
- **只回放真实值，不造数据**：不加噪声、不做随机游走、不插入人造卸压脉冲。原表 `40109总推进距离矿压数据.xlsx` 已用 `scripts/split_40109.py` 拆成 `datas/40109历史_1-400刀.xlsx`（新建面后导入历史）和 `datas/40109mock_401-422刀.xlsx`（mock 回放，22 刀）；
- 每刀整体写入一次，保持一个“演示出刀间隔”（面配置 `source.demo_cut_seconds`，默认 30 秒）后换下一刀；**22 刀放完保持最后一帧**，不循环、不退出；
- **mock 与系统始终独立**：不读配置库、不要求先新建工作面；默认**先等待**（压力点位全为 -1），演示面进入大屏时 serve 调 `POST /api/v1/opc/demo/start` 写 mock 的可写节点 `demo/start_cut`（面的下一刀）、`demo/hold_seconds`（演示出刀间隔），mock 才开始回放；开始指令保持幂等（已在回放/已放完时忽略）；重新演示走独立的 `demo/reset` 节点，不复用 `start_cut`；起始刀超出回放范围则保持等待；mock 没启动时大屏提示失败，不自动补发；另有只读节点 `demo/cut_index`（原表刀号，供项目侧核对进度）和 `demo/state`（waiting/running/finished/out_of_range）；
- **重新演示**：放完后在大屏顶栏 OPC 状态旁或工作面卡片“更多操作 → 重新演示”点击即可；服务端只回滚该面的演示刀/预测/告警/锚点/缺口/分钟证据，保留历史刀和模型，不需要重建工作面或重新训练。大屏入口回滚后立即开演，列表入口只回到 waiting；详见 `docs/现场与Mock运行.md` 3.3。
- 40109 面使用识别器 `40109-20261108`（逐刀快照）：整帧源时间一致时当轮确认新刀；源时间缺失或不一致时，连续两帧读到同一新帧才确认，避免读到写到一半的混合帧；
- 控制台按 UaExpert 的表格形态打印 `NodeId / DisplayName / Value / DataType / SourceTimestamp`（默认只打前 6 行，`--print-all` 全打）；
- 参数：`--port`、`--host`、`--data`、`--start-cut`（跳过等待，直接从原表第几刀开始）、`--hold-seconds`（配合 `--start-cut`；默认 10 秒）、`--print-all`；节奏见 `docs/仿真节奏与演示配置.md`；
- `--host 0.0.0.0` 允许其他机器连接；
- 只用于验证“OPC → 识别 → 入库/推送”链路，不代表真实进刀时刻或模型精度。

验证 mock 格式优先用页面“配置 OPC → 测试连接”（抽查首/中/尾支架，显示命名空间、数据类型、源时间和逐点结果）。不启动页面时，可以用诊断探针：

```bat
.pixi\envs\default\python.exe -c "import asyncio,json; from yyzj.ingest.mock_opcua import demo_config; from yyzj.ingest.opcua.probe import probe; print(json.dumps(asyncio.run(probe(demo_config(40109).source)), ensure_ascii=False, indent=2))"
```

40086 把 `from yyzj.ingest.mock_opcua import demo_config` 换成 `from yyzj.ingest.mock_opcua_40086 import demo_config`，并把 `demo_config(40109)` 改为 `demo_config(40086)`。

**现场测试：两个工作面同时运行 / 按面切换**

`[app] opc_mode` 控制 `serve` 的 OPC 连接方式：

| 模式 | 行为 | 适用场景 |
| --- | --- | --- |
| `all`（默认） | 启动时连接所有工作面；每个面独立重连 | 40109 mock、现场 OPC server 等多套服务同时在线 |
| `active` | 只连接当前工作面；切换时停止旧连接、启动新连接 | 现场只允许一个 OPC 连接，或只启动一个 mock server |

命令行覆盖：

```bat
serve.bat --opc-mode active
```

`active` 模式示例：

```bat
rem 40109 用 OPC mock
opcua_mock_server_40109.bat
serve.bat --opc-mode active
```

前端切换工作面时会调用：

```text
POST /api/v1/faces/activate?face=<id>
```

服务端停止旧面的 OPC 采集任务，再启动新面的采集任务；`all` 模式下该接口只更新默认面，不停止其他连接。

> `serve` 只负责连接 OPC server，不负责启动 mock。`active` 模式下切换到某个 mock 面前，
> 需要先单独运行对应的 `opcua_mock_server_40109.bat`。多个 mock 面可开多个
> `opcua_mock_server` 进程。
>
> `active` 是全局模式：多个大屏同时切换不同工作面时，以最后一次切换为准。

**前端**：顶栏显示当前工作面名称（只有一个配置时显示名称，多于一个时显示选择器）；OPC 状态胶囊悬停/点击可查看地址、IP/端口、设备与测点数量、最近采集和错误；所有 API 自动带 `face` 参数，WebSocket 使用 `/ws/realtime?face=<id>`；切换工作面会清空当前缓存并重连。

**训练器**：

```bat
python run.py trainer                         # 遍历所有工作面（daemon）
python run.py trainer --face alz-40108-opc-prod              # 只处理一个面
python run.py trainer bootstrap --all --algorithm LightGBM  # 所有面训练 LightGBM
python run.py trainer bootstrap --face alz-40108-opc-prod --algorithm RF_LSTM
```

> `bootstrap` CLI 每次只训练一个算法；页面里的“开始训练/重新训练”会把该面启用的算法作为一个批次提交，
> 由用户选择串行或并行。自动增量训练也会把同一面所有到期的算法合成一个批次，按该面 `parallel_training` 执行。

**串行/并行训练**：

- “训练模型”对话框可选择**并行/串行**，默认串行；默认取该面 `[train] parallel_training`，也可在“算法参数 → 通用训练”按面覆盖；
- 串行：同一工作面的算法逐个训练，训练器默认一次只执行一个面任务；
- 并行：一个面 bootstrap 时，四个算法各起一个训练子进程，父任务只负责导入历史、汇总进度和失败原因；
- 两个面同时并行训练时，两个面级任务并行，算法进程总数最多 `max_parallel_algorithms`（默认 8）；
- 两个面首次部署时，建议先分别创建工作面、完成 OPC 配置，再重启一次 `serve` 让两个面都加载，然后分别导入历史并提交训练；
- 全局并发由 `[train] max_parallel_jobs`、`max_parallel_algorithms` 控制，并按 CPU/内存自适应下调；
  默认 8 是上限，内存或核数不足时会降到更低；需要强制 8 路时设 `parallel_adaptive=false`；
- 每个 worker 独立进程；任务日志按任务号写在 `var/logs/jobs/<job_id>.log`，取消任务只终止当前批次的 worker；
- `trainer-child.log` 每次拉起 trainer 前超过 8 MB 就轮转（保留 3 份），trainer 的控制台输出不再重复写入它；
- 每面业务库打开时只比对关键表列名。结构对不上直接报“业务库结构与程序不一致”，由人删除 `var/faces/<id>/` 后按首次部署流程重建，不做任何自动迁移；
- 8 路并行不是 8 倍速；总 CPU 工作量不变，收益主要是缩短等待和避免 PINN 等长任务独占训练器。

**模型**：

- OPC 实时数据更新主项目的预测模型训练数据（RF_LSTM/LightGBM/PB_HGB）；
- 新工作面没有可用预测模型时，大屏会显示算法不可用，需先 bootstrap/trainer；
- 切刀识别模型按面管理：现场 40108 默认使用内置 40108（221 架）；40086/40109 演示各用逐刀快照识别器；其他面可积累操作员确认刀号后训练专用模型；
- 现场数据未到位前，不要调低阈值或改判定规则。

### 1.13 Mock 验收要点

现场部署前双击 `opcua_mock_server_40109.bat`（无参数；逐刀回放 40109 第 401–422 刀真实数据，等 serve 发出开始指令后才出刀）或 `opcua_mock_server_40086.bat`（40086 演示，回放第 1001–1025 刀），验证：

```text
OPC UA → 切刀识别 → 入库/WebSocket → 预测 → 审核 → 训练数据
```

**边界**

- mock/replay 只验证链路，不能判断现场计刀精度或预测准确率；
- `time_step_seconds` 会把时间压缩，候选刀时间不是真实历史时间；
- mock 写入 `cuts.source = "mock"`，训练器按合成数据标记；
- 40109 示例使用逐刀快照识别器 `40109-20261108`，结构可跑，页面会提示“识别精度未验证”。

**工作面配置必查**

| 项 | 要点 |
| --- | --- |
| `id` | 一个面一个 id；切换/URL/目录都用它 |
| `n_supports` | 必须同时等于历史表列数和 OPC 点位数；与识别模型训练支架数不一致时只警告 |
| `source.type` | 只能是 `opcua` |
| `source.url` | mock 用 `opc.tcp://127.0.0.1:40109`；现场用真实地址 |
| `source.index_start/end` | 范围长度必须等于 `n_supports` |
| `source.refresh_seconds` | 演示面由出刀间隔 ÷ 6 自动推算；未设演示节奏的 mock 可设 1；现场通常 `60` |
| `source.demo_cut_seconds` | 仅 mock 演示面：演示出刀间隔（秒，5–600；40109 预设 30、40086 预设 10）；设置后业务时钟按历史刀间隔推进，`time_step_seconds` 不生效；现场面不允许 |
| `source.time_step_seconds` | 未设演示出刀间隔的 mock 面才用：每次读取前进的模拟秒数；现场必须为 `0` 或删除 |
| `source.tag` | mock 用 `mock`；现场用 `opcua` |
| 识别模型 | 不在工作面配置里选路径；系统按“面启用版本 → 内置 40108”解析，支架数不一致时卡片/顶栏提示精度未验证 |
| `recognizer.state` | 每个面独立路径，不能共用 |
| `recognizer.start_cut` | 新建面固定为 `1`；导入历史后由 `numbering_state.next_cut_no` 和库内末刀接管，不需要手工改；已有候选刀时改它会被拒绝 |
| `recognizer.base_distance_m` | 新建面固定为 `0`；导入历史后距离从末刀推进距离接续 |
| `recognizer.maintenance_*` | mock 必须设 `0/0`（否则模拟时间落在检修窗内不会出刀）；现场必须恢复真实检修窗口 |
| `threshold` / `min_gap_bins` / `valid_ratio_min` | 现场留空用模型内置值，**不要为了出刀调低**；40109/40086/40180 逐刀快照识别器没有阈值，mock 预设也不再覆盖 `threshold` |

**操作顺序**

1. `serve.bat`；
2. 页面里新建“40109 演示”工作面，配置 OPC（`opc.tcp://127.0.0.1:40109`）并测试，保存后点顶部“重启 serve”；
3. 导入 `datas/40109历史_1-400刀.xlsx`，手动开始训练，等四算法全部就绪；
4. 双击 `opcua_mock_server_40109.bat`（先后顺序不限：mock 启动后所有点位为 -1、不出刀，直到收到开始指令）；
5. 点“进入大屏”：serve 向 mock 发出开始指令（起始刀 = 面的下一刀，间隔 = 演示出刀间隔），第 401 刀起逐刀出现；
6. 杀掉 serve 或关闭 mock 窗口即可停止；22 刀放完后 mock 保持最后一帧，不会自动退出。

**关键现象**

- 默认每刀保持 30 秒（演示出刀间隔）、采集周期自动推算为 5 秒；只用于本地链路验证，不代表现场 60 秒节奏。
- 历史导入前识别器识别出的刀会被丢弃；mock 在收到开始指令前不出刀，所以启动先后无所谓，导入后第一刀是第 401 刀。
- 没有候选刀时先查：mock 窗口是否在发数、面的识别器是否为 `40109-20261108`、检修窗口是否为 `0/0`、OPC 配置的采集周期是否 ≤ 保持秒数的 1/3。
- `serve` 在 mock 启动前会打印连接失败并自动重连，这是预期现象。
- 只新增 1 刀时 `trainer once --mode finetune` 会提示等待 30 刀验证窗口，这是正常保护。
- 多工作面同时在线用 `opc_mode = "all"`；只连当前面用 `serve.bat --opc-mode active`。

### 1.14 刀号标定

刀号由识别事件顺序决定（`start_cut + k - 1`），停机、断采不会产生数字缺口；但程序停着的那段时间里现场进了几刀，系统无从知道。因此：

- **系统只管“已处理到哪”**：库里 `max(cut_no)` 就是程序结束时的刀数，崩溃前未入库的候选刀由启动重放补回；不需要操作员记录“结束刀数”。
- **操作员管“现场现在到哪”**：大屏“设置 → 刀号标定”或首页卡片“更多操作 → 刀号标定”，只填一个 **现场已推进到** N（现场实际推进到的刀号），保存后系统已处理到第 N 刀、下一刀预测第 N+1 刀。
- **N 必须大于库内末刀 M**，等于或更小都拒绝（422）；输入框默认填 M+1（标定过且当前刀已领先时填当前刀），只是允许的最小值 / 现状值，**不代表系统建议**，界面提示操作员按现场实际推进情况核对。识别器误检多出的刀在审核里作废，不靠标定往回改。
- **只影响下一刀**：历史刀号不动；第 M+1…N 刀记为一条缺口（`opc_gaps.confirmed_missing = N − M`），大屏会看到一次跳号（这是真实的漏刀，不是错误）。
- **纠正手误**：新刀到来前可以再次标定（基准仍是库内末刀），上一次标定写的缺口作废，换成新的。
- **没有编号门禁**：新刀照常走审核（待处理 / 数据检查 / 自动放行），审核通过即参与评分和训练，不需要额外“确认编号”。`numbering_state` 里遗留的 `confirmed_until_cut` / `numbering_confirmed` 两列保留但不再读。
- **标定期间**：接口持有该面 `ingest_lock`，保存后立即重推 live 与预测，不等 OPC 周期。
- **压力热力图辅助**：标定对话框上方显示“时间 × 支架号”的压力云图（来自原始分钟证据 `opc_minutes`），格子取时间片内**最小**压力，使降柱移架的低压格（白/蓝）连成往返轨迹，往返一次即一刀；长时间红色是检修或停采。黑色竖线是系统识别出的每刀，橙色虚线是标定跳号（第 M 刀后标定为第 N 刀）。默认以最近一条分钟证据为终点往前 48 小时，可切 24/48/72 小时或自定义（最长 7 天），可切左前/右前立柱；时间片默认 5 分钟，窗口变长时自动放大（10/15/20…分钟），列数不超过 600；缩放只在前端进行。所选窗口首尾没有分钟数据时，横轴自动缩到实际有数据的时段并注明该时段，避免大片空白被误认为系统出错；**窗口中段断档**（整片没有任何读数）留在图上当空白，并在图下写明有几段、共约多久。**整片压力都低于 `clean.min_valid_mpa`（默认 5 MPa）的时间片按“停机或无有效读数”画成灰色底带**，不再画成 0–5 MPa 的白格——现场停机或网关把点位写成 0 时，几小时的白墙既像渲染故障，也容易被误数成一刀；图例和提示都会说明这一段按停机处理。图只作参考，不会自动填刀号；没有分钟数据或数据稀疏（覆盖率 < 30%，如 40109 逐刀快照演示）时给出提示，表单照常可用。色阶固定：0–5 白、5–25 蓝、25–38 绿、38–42 黄、42–48 红、≥48 深红（MPa）。
- **为什么不跳刀**：热力图下方显示最近一次判刀状态（判断时间、活动概率、有效支架比例、状态文字，来自 `GET /opc/decisions`），识别器判刀异常时状态里会写“判刀异常，本周期未计刀：…”；OPC 弹层另有单独一行“识别器判刀失败（不计刀，采集照常）”。判刀异常只影响当前这个判断周期，采集与分钟证据继续，编号不会被打乱。

新增接口：

| 接口 | 用途 |
| --- | --- |
| `GET /api/v1/faces/{id}/anchor` | 库内末刀 `max_cut`、当前刀 `current_cut`、预测刀 `next_cut_no`、最小标定值 `min_anchor_cut` |
| `POST /api/v1/faces/{id}/anchor` | `{anchor_cut}`（`operator`、`note` 可选），必须大于库内末刀 |
| `GET /api/v1/opc/minutes` | 最近 7 天原始分钟证据，供人工核对漏检/误检 |
| `GET /api/v1/opc/heatmap` | 刀号标定热力图：`hours`（默认 48，≤168）或 `start`/`end`，`side=left` 或 `right`；返回 `times`、`values[时间片][支架]`（时间片内最小值）、`bin_minutes`、`coverage`、`cuts`、`anchors`，以及 `low_mpa`、`stalled`（整片压力都低于 `low_mpa` 的停机时间片）、`interruptions`（整片无读数的时间片区间） |
| `GET /api/v1/opc/decisions` | 每 5 分钟判断的 score 时间轴；标定对话框用它显示“最近一次判刀状态” |

### 1.15 现场使用要点

现场只连接真实 OPC UA，不启动 mock。现场与 mock 的操作步骤见
[`docs/现场与Mock运行.md`](docs/现场与Mock运行.md)。

**工作面配置**

- 每个工作面一行，存在中心配置库 `config/yyzj.db` 的 `faces` 表；字段说明见 4.1.2 节。
- `source.type` 只支持 `"opcua"`，填现场地址、命名空间、NodeId 模板、支架范围、点位。
- 现场 `refresh_seconds` 通常为 `60`；`time_step_seconds` 必须为 `0` 或不填。
- 现场 `source.tag = "opcua"`。
- `n_supports` 必须同时等于历史表列数和 OPC 点位数；识别模型按 40108（221 架）训练时，本面支架数不同只提示精度未验证，不阻止运行。
- 识别模型默认使用现场 40108 的内置模型；新面先跑起来，积累操作员确认刀号后再训练专用模型（见 1.16）。
- 新建面 `recognizer.start_cut=1`、`base_distance_m=0`；导入历史后由 `numbering_state` 和库内末刀接管，不需要手工改。
- 检修窗口、压力预处理口径必须与现场/模型一致；`threshold` 等保留模型内置值。

**启动**

```text
check.bat
serve.bat
# 页面：新建工作面 → 配置 OPC → 重启 serve → 导入历史并训练
```

- `serve` 默认 `opc_mode="all"`，连接所有已加载工作面；现场只允许一个连接时，在“设置 → 通用参数 → app”改成 `active` 并重启。
- 训练器由 `serve` 在提交训练任务时自动拉起，不需要单独启动。
- 页面是唯一入口：`serve` 不启动 mock；没有工作面时显示空态引导，不会回退旧单面配置。

**验证**

- `/api/v1/faces`、`/api/v1/status?face=<id>`、`/api/v1/cuts/latest?face=<id>`；
- WebSocket `/ws/realtime?face=<id>` 能看到 `reading` / `prediction` / `evaluation`；
- `/api/v1/surface?face=<id>` 有实测和新刀预测；
- 日志在 `var/logs/serve.log`、`var/logs/trainer.log`。

### 1.16 识别模型按面训练

切刀识别模型决定“OPC 原始压力 → 候选刀”，与四个预测模型相互独立。

- **识别器与识别模型**：识别器是 `recognizers/<id>/` 下的一个代码包（目录名即 ID，如 `40108-20261108`），新建时按工作面名称自动给初值，首次“配置 OPC”时确认；保存后页面当前不再提供重新打开 OPC 配置的入口，更换识别器需通过 API（OPC 任务停止时）。识别模型是识别器加载的权重文件，可以没有（逐刀快照 `40109-20261108`、`40086-20261108` 无模型、不可训练，界面和 API 都禁用识别模型训练）。接口与替换方法见 `docs/识别器接入指南.md`。
- **默认**：新面默认识别器 `40108-20261108`，用其内置 `model.joblib`（221 架）。支架数不同时，工作面卡片和大屏顶栏显示“识别精度未验证”，不阻止运行。
- **存放**：内置模型在 `recognizers/<id>/model.joblib` + `meta.json`；按面模型在 `var/faces/<id>/models/recognizer/<识别器ID>/vNNNN/`（按识别器分开，切换识别器不会误加载别的识别器的模型），单独编号，不与预测模型 `vNNNN` 冲突。旧布局 `models/recognizer/vNNNN` 启动后自动迁入 `40108-20261108/`。
- **标签来源**：只使用本系统里操作员确认过的刀号；不使用西门子/Excel 版识别程序的“进刀时间”当标签。
- **门槛**（`recognizer_train` 全局配置）：确认刀数 ≥ 50 且有效分钟数据 ≥ 3 天。50–100 刀时结果标注“样本偏少，结论仅供参考”。
- **操作**：工作面卡片“更多操作 → 识别模型” → 查看门槛进度 → “开始训练”。也可用 CLI：

  ```text
  python run.py trainer recognizer --face <id> [--force]
  ```

- **结果**：训练产出 `candidate` 候选版本，**不会自动启用**。对话框会展示新模型与当前模型在留出时段上的回放对比（命中、误检、漏检、召回率、精确率）；确认后再“启用”。
- **生效**：启用/回退后不需要重启 serve；OPC 循环在下一个判断周期边界热加载模型，识别状态（预热窗口、刀号、方向）沿用。加载失败时继续使用旧模型并记录错误。
- **清空/删除**：删除工作面或清空工作区会连同该面训练的识别模型一起删除；版本只保留最近 `keep_versions`（默认 5）个加当前启用版本。

---

## 2. 技术思路

### 2.1 进程与数据流

```
[现场 OPC UA] ──批量读──► OpcUaReader ──► CutService（切刀识别）──┐
[OPC mock/replay] ──同一条链路──►                                  │
                                                                   ▼
        ┌────────────── serve：FastAPI + uvicorn ───────────────────┐
 大屏 ◄WS┤ 接入 → 数据检查 → 入库(待处理/自动放行) → 评分上次预测     │
 大屏 ◄HTTP┤ → 预测下一刀 → 推送；并托管 web/；按 face 隔离 WebSocket │
        └──────▲──────────────────────────────────┬───────────────┘
               │ 热加载 active 版本                 │ 训练请求 / 运行时设置
        var/faces/<id>/models/  ◄──写── [trainer] ──读── var/faces/<id>/yyzj.db
```

- 每个工作面独立 `Config`、`Db`、`Service`、模型目录和识别状态；`serve` 单进程内按 `face` 路由。
- OPC UA 采集是 `serve` 的后台任务；断线自动重连，不阻塞其他工作面。
- `source.type = "opcua"` 是唯一数据源；本地验收同样走 OPC UA mock。
- 训练和推理共用各算法目录下的 `features.py`，保证特征口径一致。

### 2.2 数据特征（以 40109 为例）

> 多工作面下，每个面的支架数、推进距离和历史表由工作面配置决定。下面统计量来自
> 40109（172 台）历史数据，只用于说明数据形态；现场 221 台工作面需用该面历史表重新统计。

- 宽表 `datas/40109总推进距离矿压数据.xlsx`：`相对刀数, 推进距离/m, 进刀时间, 1#..172#`。RF_LSTM、LightGBM、PB_HGB 的独立 `main.py` 读取展开后的长表（列 `工作面距离/m, 工作面长度/m, 顶板压力/Mpa`）；长表文件 `datas/40109总推进距离矿压数据集.xlsx` **不随仓库提供**，需要从宽表展开后自己放入，或用 `--data` 指定（LightGBM 的路径是硬编码的）。PINN 的 `main.py` 直接读宽表。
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
| `RF_LSTM` | 随机森林–长短期记忆网络堆叠集成回归模型 | `algorithms/rf_lstm/models.py`（`Ensemble`）+ `algorithms/rf_lstm/features.py` |
| `LightGBM`| 轻量级梯度提升树                     | `algorithms/lightgbm/main.py` + `algorithms/lightgbm/adapter.py`              |
| `PINN`    | 物理信息神经网络                     | `algorithms/pinn/main.py` + `algorithms/pinn/adapter.py`           |
| `PB_HGB`  | 物理基线+HGB 修正模型                | `algorithms/pb_hgb/models.py` + `algorithms/pb_hgb/features.py`               |

算法注册表与统一推理协议见 `yyzj/core/algorithms.py`（`ALGORITHMS` / `DEFAULT_MAIN` / `Predictor`），具体实现由各目录的 `plugin.py` 提供；新增算法的完整步骤见 [`docs/算法接入指南.md`](docs/算法接入指南.md)。

算法启用范围在**新建工作面时选择**（默认四算法全选 RF–LSTM / LightGBM / PINN / PB–HGB），保存在配置库 `faces.algorithms`，创建后页面不再提供修改入口；未指定时沿用全局 `algorithm` 配置。未启用的算法不加载模型、不进入大屏勾选列表，`POST /predict` 与 `POST /train` 也会返回“算法未启用”；`GET /models?algorithm=` 仍可查看它的历史版本。所选算法全部就绪后工作面才允许进入大屏。

按工作面的算法参数（`train/lags`、LightGBM `lag_steps/valid_min/roll_windows`、PINN `members/epochs/patience/finetune_epochs/refit/device`、PB_HGB `half_life`、清洗阈值）在首页卡片右上角“更多操作 → 算法参数”中设置；保存后需重新训练对应算法，部分参数需重启 serve 生效。

**RF_LSTM**

- **目标**：已知第 t 刀及之前，预测每个支架第 t+1 刀压力（horizon=1）。对外接口、WebSocket 和大屏只承诺一步。
- **清洗**：`-1`、NaN、低于 5 MPa（移架/未初撑）、高于 60 MPa 视为无效（NaN）；不作训练目标。作为特征时用本支架最近一次有效值填充，最初用支架均值。
- **审核影响**：审核时忽略的支架按无效处理；被作废的刀整行按无效处理，但保留时间位置，避免特征窗口错位。
- **特征**（只用过去）：本支架过去 `lags=5` 刀；左右各 2 个支架当前刀与上一刀；近 5 刀均值/标准差；近 5 刀有效数；全工作面当前刀均值及相对近 20 刀均值的偏离（来压状态）；支架位置；进刀时间间隔。
- **模型**：RF 使用上述表格特征；LSTM 按“同一支架沿时间长度 5”的序列建模，通道为本支架、左右邻支架、全工作面均值、有效标记，各支架共享一个模型（40109 为 172 台）。
- **融合**：RF、LSTM、“沿用上一刀”三路预测做线性融合，在内部验证段（训练段最后 15%）上拟合；之后 RF 在全部训练段重训，LSTM 微调 `refit_epochs=2` 轮。**融合结构保持不变**，已知的系数不稳定问题记录在 `TODO.md` 第 1 条。
- **评估**：MAE、RMSE、相对误差 <10%/<20% 占比，并与“沿用上一刀”基线对比；离线 CDF 图存入版本目录。
- **版本包**：`var/faces/<id>/models/vNNNN/` 包含 `rf.joblib`、`lstm.keras`、`meta.json`（融合系数、缩放参数、特征配置、指标）与 `cdf.png`。
- **多步预测**：`predict_next(horizon=2..5)` 仅作内部研究，不作为对外契约。预测第 t+2 刀时，第 t+1 刀 `n_supports` 个支架值全部是模型生成的，`face`、`face_dev`、邻支架等强特征也随之变成预测值；在单支架相邻两刀相关仅 0.39 的前提下，h≥3 会向工作面均值收敛，误差只增不减。多步误差增长评估见 `python -m algorithms.rf_lstm.horizon_eval`（或 `pixi run eval-horizon`）。
- **与旧研究脚本的区别**：当前实现只使用过去信息；旧研究脚本使用“距离后 1/2 段”等含未来信息的特征、LSTM 沿支架方向拼接、并把 `-1` 当真实压力，已从仓库移除。RF_LSTM 的训练/推理共用 `algorithms/rf_lstm/features.py`。

**LightGBM（轻量级梯度提升树）**

- **数据与特征**：把本地库 `cuts` 展开成「推进距离 × 工作面长度 × 压力」长表，按支架构造 30 刀滞后、差分、滚动统计和同断面邻支架空间特征，共 61 维。
- **模型**：LightGBM 点回归 + 0.1/0.9 分位回归 + CQR 校准；输出下一刀 `n_supports` 个支架及 80% 区间。
- **训练**：`python run.py trainer bootstrap --face <id> --algorithm LightGBM` 首次训练；之后由训练器按新增审核通过刀数触发重训，版本包为 `point.joblib / low.joblib / high.joblib / meta.json`。
- **与 RF_LSTM 的区别**：LightGBM 只使用审核通过的刀训练，预测时使用除已作废外的全部历史刀；没有预训练权重，首次启动会训练初始版本。

**PINN（物理信息神经网络）**

- **数据与特征**：把 `cuts` 还原为当前面 `step_m × support_spacing_m` 的推进/工作面网格，取最近 8 个断面 × 5 个支架位置窗口 + 9 个工程特征，预测下一断面压力。
- **模型**：Modified-MLP 集成，带扩散方程 PDE 残差约束；区间由 conformal/ACI 校准。
- **训练**：`python run.py trainer bootstrap --face <id> --algorithm PINN` 在当前面历史数据上训练；默认 CPU、1 成员、50 epochs、patience 20（早停）、batch 1024、PDE 128 配点隔步，可按面在“算法参数”中调大。`finetune` 从冠军权重微调 8 轮；训练通过后默认不重复补训（`refit="none"`，可改 `"light"`），训练进度按成员/epoch 写入任务日志。
- **迁移**：`algorithms/pinn/artifacts/cache` 的旧 40109 预训练包只允许 172 架 / 1.75 m / 0.865 m 的显式迁移，不作为新面默认路径。
- **与 RF_LSTM 的区别**：PINN 是网格输入，推理时边缘 `half_w` 列不参与窗口，平台用最近列补齐到该面 `n_supports` 个支架；版本包为 `member_*.pt / scaler.joblib / meta.json`，成员数按 meta 动态检查。

**PB_HGB（物理基线+HGB 修正模型）**

- **数据与特征**：`cuts` 清洗后按「刀 × 支架」展开；物理基线用每台支架历史压力的 EWMA（半衰期 22 刀，约一个来压周期）外推到下一刀，HGB 只拟合「实测 − 基线」的残差；另用 0.1/0.9 分位回归 + 共形校准给出 80% 区间。
- **模型**：`HistGradientBoostingRegressor` 点回归 + 两个分位回归，训练与推理共用 `algorithms/pb_hgb/features.py`；输入只使用当前及以前各刀，无效读数按邻域/支架均值填充。
- **训练**：`python run.py trainer bootstrap --face <id> --algorithm PB_HGB` 首次训练；之后由训练器按新增审核通过刀数触发重训，版本包为 `hgb.joblib / low.joblib / high.joblib / meta.json`。HGB 不支持增量学习，`finetune` 与 `full` 都从头训练。
- **与 RF_LSTM 的区别**：只使用审核通过的刀训练；显式建模物理基线，HGB 学残差而不是压力绝对值；`algorithms/pb_hgb/` 仍保留 `zhijia_5min.py`、`zhijia_forecast.py` 等独立研究脚本。

### 2.4 数据接入、切刀识别与 mock

**现场主路径：OPC UA**

- `yyzj/ingest/opcua/client.py` 按工作面配置的 `source.url`、`namespace_index`、`node_id_template`、支架范围和点位批量读取；
- `yyzj/ingest/opcua/loop.py` 把每轮快照交给工作面所选识别器（`recognizers/<id>/plugin.py` 的 `create_service`）创建的服务；它继承平台层 `yyzj/ingest/recognizer/tracker.py` 的 `CutTracker`，只覆盖“判刀”，刀号/距离编号、锚点、重编号、投递与重放状态、检修暂停、state 文件都由 `CutTracker` 统一负责；
- `40108-20261108`（压力特征 + 模型）按 `decision_minutes`（默认 5 分钟）判断；`40109-20261108`、`40086-20261108`、`40180-20261121`（逐刀快照）逐帧比较；产生候选刀后直接调用 `Service.ingest_cut`；
- 候选刀进入数据库、WebSocket、预测和训练数据；
- 连接失败会自动重连，并在 `serve.log` 中记录 `face=<id>` 和重连间隔。

**OPC UA mock**

- `opcua_mock_server_40109.bat` 是**独立的 OPC UA mock 程序**：双击即可；逐刀回放 `datas/40109mock_401-422刀.xlsx`（原 40109 总表第 401–422 刀的真实压力，172 台支架），监听 `opc.tcp://127.0.0.1:40109`；不加噪声、不做随机游走，放完 22 刀后保持最后一帧；
- `opcua_mock_server_40086.bat` 是 40086 演示面的 mock：逐刀回放 `datas/40086mock_1001-1025刀.xlsx`（取自 40108 总表第 1001–1025 刀的真实压力，221 台支架），监听 `opc.tcp://127.0.0.1:40086`；启动后等待 serve 开始指令，默认每刀 10 秒，放完 25 刀后保持最后一帧；
- `opcua_mock_server_40180.bat` 是 40180 标定验收 mock：`--start-cut 801` 先回放 `datas/40180mock_801-1025刀.xlsx` 的 801–900，随后压力写 -1 等待 `demo/resume`；恢复后回放 901–950，951–1000 每 5 秒写 2.5 MPa 停机段 50 个间隔；`demo/cut_index` 在停机段保持 950；
- 40109/40086 mock 支持 `demo/reset` 复位节点：放完后点大屏顶栏 OPC 状态旁或工作面卡片菜单的“重新演示”，服务端回滚本轮演示数据并让 mock 回到 waiting，再从第 401 / 1001 刀重放；不需要重启 mock 窗口或重新训练；40180 通过 `demo/resume` 继续；
- 用法与现场 OPC 服务器一致：启动 mock（先后不限），在首次“配置 OPC”里填对应地址并测试连接；serve 不启动/停止 mock，设置页也没有“OPC 模拟”；
- 每刀保持时间取演示面的“演示出刀间隔”（40109 默认 30 秒、40086 默认 10 秒，建面时取默认值，首次“配置 OPC”时可改，运行中不调速）；控制台按 UaExpert 的表格形态打印 `NodeId / DisplayName / Value / DataType / SourceTimestamp`，并附原表的刀号/进刀时间/推进距离供人工对照；
- 参数：`--port`、`--host`、`--data`、`--start-cut`（跳过等待）、`--hold-seconds`、`--print-all`；节奏与配方见 `docs/仿真节奏与演示配置.md`；
- **不生成刀号/推进距离**：mock 与项目完全解耦，编号只由识别器和操作员锚点决定；mock 数据写入 `cuts.source = "mock"`，训练器把它视为合成数据；`trainer.core.purge_sim` 可清理 `sim`/`mock` 数据。

**切刀识别参数**

- 在工作面配置的 `recognizer` 段设置状态文件、判断周期、起始刀号/距离、检修窗口和预处理口径；
- 识别器由 `recognizer.id` 指定（`recognizers/` 下的目录名，缺省 `40108-20261108`）；识别模型不按面配置路径：系统按“面启用版本 → 识别器内置模型”解析；不同工作面不能共用 state 文件；
- 现场数据未到位前，不要为了“有输出”调低阈值或改判定规则，详见 1.12 节和 mock 验收文档。

### 2.5 数据检查与人工处理

> 界面用词以 `docs/界面术语表.md` 为准：数据检查 / 待处理 / 已确认 / 自动放行 / 已作废 / 忽略支架。
> 代码、数据库字段与 API 参数仍保留 `qc`、`pending`、`excluded` 等内部名称，不影响现有接口。

审核单位是一刀（当前工作面 `n_supports` 个支架一批）。数据检查规则分两类：**拦截**（整刀转待处理）与**自动忽略**（只影响命中支架，整刀照常入库）。

| 规则         | 处理     | 说明（阈值默认值见 `yyzj/config.py` 的 `ReviewCfg`，可在“设置 → 通用参数 → 审核规则”修改） |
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
- 待处理积压超过 `pending_block_alert`（默认 50 刀）时写 `events` 并推送积压告警，数量在审核抽屉内查看；顶栏不显示待处理数量。积压期间训练只吃已确认/自动放行的数据，模型会停在某个时间点——这是“宁可模型旧，不可模型脏”的设计行为，不自动降级为 `auto`，但必须让人看见。

### 2.6 模型上线（冠军/挑战者）

- **触发**：自上一版本训练截止刀号之后，新增 `train_every_n_cuts`（默认 30）刀审核通过数据 → 增量训练；距上次非 rejected 的全量训练超过 `full_retrain_hours`（24 h）→ 全量训练；也可在大屏或 `POST /train` 手动触发。数据不足或训练异常只记录并继续轮询，守护进程不退出。挑战者未通过后需至少 1 刀新数据才会再训；训练器退出后不会自动拉起，由人在界面手动启动。
- **训练方式**：`finetune` 在最近 `train_window_cuts` 刀上重训 RF（RF 不支持增量），LSTM 在当前权重上微调 `finetune_epochs` 轮；`full` 全部从头训练并重新拟合融合系数。
- **验证**：固定使用最近 `holdout_cuts`（30）刀连续段，训练只用其之前的数据；该窗口必须整段落在当前 active 版本训练截止之后，否则报“等待新数据”。
- **通过条件**：`challenger_mae <= champion_mae × (1 + promote_tolerance=2%)` **且** `challenger_mae <= persistence_mae × (1 - baseline_margin=3%)`。
- **状态机**：`rejected`（未通过，只记数据库，不写模型目录）/ `candidate`（通过，等待人工上线）/ `active`（当前服务版本）。同一冠军 + 同一训练方式连续 `promote_min_rounds=2` 轮通过只是“推荐上线”，不会自动切到 `active`；模型上线一律由人在“模型版本”中确认，唯一例外是首次部署 bootstrap 训练完成后直接上线。冠军变更或任一轮失败即清零连续计数。
- **回归告警**：连续 2 刀实测 MAE 高于“沿用上一刀”基线时推送 level 1 告警，**不自动回滚**；`escalate_on_regression=true` 时当刀还会自动转待处理。
- **训练器心跳**：空闲时每 10 分钟打印一行日志（active 版本、训练截止刀号、新增已确认/自动放行刀数、待处理数），用于发现“训练静默停摆”。
- **训练陈旧度**：`/status` 的 `model` 字段返回 `age_hours`（距上次训练小时数）与 `behind_cuts`（最新刀号 - 训练截止刀号）；模型管理对话框顶部显示“X 前 · 落后 N 刀”，>48 h/60 刀黄色，>7 天/150 刀红色。
- **删除/重置工作面**：先停止该面 OPC 采集，再在线程里删数据目录；目录被占用时直接返回错误，由人再点一次。历史导入全程持有该面的 ingest 锁，期间采集循环的计刀会等待，导入完成并同步刀号后才继续。运行数据可以丢：结构升级或数据异常时，删除 `var/faces/<id>/` 后按首次部署流程重建该工作面。
- **整目录拷贝部署**：新建工作面时识别 state 路径存为相对路径（`var/faces/<id>/recognizer_state.json`，相对项目根目录），拷贝到别的盘符/目录后仍然有效。旧库中已有的绝对路径不再自动改写；遇到时删除该面运行数据重新部署。
- **预测与评分**：已评分的预测（`mae` 已写入）视为“当初对该刀做的预测”，不会被晚到的重新预测覆盖；新刀接入（入库、评分、重新预测）与训练后热加载的重新预测互斥。
- **识别窗口预热**：`40108-20261108` 这类按“有效判断周期窗口”判刀的识别器，断线/停机超过窗口长度后要重新攒够预热周期才恢复判刀；进入预热时推送告警（含预计恢复时间，提示留意漏刀并用刀号标定补记），预热完成再提示一次；逐刀快照识别器不需要预热。识别模型热加载失败的提示保留在 OPC 状态里，直到下一次热加载成功。
- **判刀异常隔离**：识别器插件自己的异常（漏导入符号、模型特征不一致、判刀代码报错）只让**当前判断周期不计刀**：采集与分钟证据继续、编号不动、state 照常落盘，异常写进 `state.decision_error` 并在 OPC 弹层单独显示“识别器判刀失败（不计刀，采集照常）”，判刀恢复后自动清空。采集循环不再把这类异常当成“OPC 采集失败”断开重连——2026-11-21 现场就是这样把 40108 少导入 `nanarr` 的 bug 伪装成网络故障，14 小时没出一条候选刀（见 TODO.md）。
- **识别器冒烟**：`run.py check` 会按插件目录构造识别服务、喂一段合成分钟数据把判刀真的跑一遍（预热 + 至少一次判刀 + state 落盘），插件“能导入但不能判刀”会直接在自检里报红；对应测试 `tests/test_recognizer_smoke.py`。
- **上线**：大屏“模型版本”中人工选择版本上线；上线只检查模型文件是否存在，切换后如果服务内加载失败会如实报错，由人重新选择版本。定时训练只产出候选/推荐版本，不会自动上线。`bootstrap` 是唯一例外：四个算法训练完成后直接上线，否则大屏门禁过不去。
- **版本与回滚**：任何非 rejected 历史版本都可在大屏一键上线；服务检测到 active 变化后热加载，无需重启。`prune_versions` 对每个算法保留最近 20 个版本 + active 版本 + 待确认上线的 candidate，其余（含现场真实数据训练的旧版本）只删模型文件，保留 `meta.json`；已清理版本不能再上线。
- **版本号**：全局 `vNNNN` 递增；未通过版本只消耗版本号、不生成目录，因此目录编号可能跳号。

---

## 3. 代码结构

```
config/yyzj.db             中心配置库：global_config / faces / jobs / processes / audit_log
datas/                     历史宽表与 mock 回放数据（40109、40086 等）
docs/                      文档索引、现场与 mock、历史入库、识别器/算法接入、界面术语（deploy 只带现场人员.md、现场与Mock运行.md）
recognizers/               切刀识别器插件（每个子目录一次交付，目录名即识别器 ID；整目录可替换）
  40086-20261108/          逐刀快照（40086 演示：mock 回放 40108 第 1001–1025 刀，无模型）
  40108-20261108/          40108 现场工作面识别模型（压力特征 + 模型，221 架，可按面训练）
  40109-20261108/          逐刀快照（40109 演示：mock 回放真实第 401–422 刀，无模型）
packages/                  打包输出（build-packages.bat / git-package.bat 生成）
scripts/                   launch.py（守护启动）、machine_code.py（机器码源码，deploy 改用独立 exe）、package.py/build_packages.py/git_package.py（打包）、split_*.py（拆历史数据）
algorithms/                 算法集成包（外部研究者交付 main.py，平台负责集成）
  registry.py               算法导出配置：名称/包/配置 section/版本文件/有效口径
  rf_lstm/                  算法：随机森林–长短期记忆网络堆叠集成回归模型
    features.py             特征工程（训练与推理共用）
    models.py               RF + LSTM + 线性融合，训练/微调/推理
    bundle.py               版本包读写：rf.joblib / lstm.keras / meta.json
    horizon_eval.py         多步误差增长离线评估（研究用）
    plugin.py               统一算法接口（训练器/服务调用）
    predictor.py            下一刀推理
    main.py                 独立训练/评估脚本（支持 --fast / --demo）
  lightgbm/                 算法：轻量级梯度提升树
    main.py                 原研究脚本（数据读取、特征、训练、评估）
    adapter.py              平台适配：cuts→长表特征、训练/评估、下一刀推理
    bundle.py               版本包读写：point/low/high.joblib + meta.json
    plugin.py               统一算法接口（训练器/服务调用）
    predictor.py            下一刀推理
  pinn/                     算法：物理信息神经网络
    main.py                 原单文件训练/预测/评估脚本
    adapter.py              平台适配：cuts→网格、按面训练/迁移导入、下一刀推理
    bundle.py               版本包读写：member_*.pt + scaler.joblib + meta.json
    plugin.py               统一算法接口（训练器/服务调用）
    predictor.py            下一刀推理
    artifacts/cache/        旧 40109 预训练成员与评估缓存（仅迁移/回归）
  pb_hgb/                   算法：物理基线+HGB 修正模型
    features.py             物理基线（EWMA）+ 修正特征（训练与推理共用）
    models.py               残差 HGB + 分位回归 + 共形校准
    plugin.py               统一算法接口（训练器/服务调用）
    predictor.py            下一刀与多步曲面推理
    bundle.py               版本包读写：hgb/low/high.joblib + meta.json
    main.py                 独立训练/评估脚本（支持 --fast / --demo）
    zhijia_5min.py          5 分钟头：压力预测、80% 区间、移架预警
    zhijia_forecast.py      前方压力水平 + 监测系统 Excel 读取
    zhijia_nextcut.py       下一刀独立研究脚本
    demo_nextcut.py         下一刀演示脚本
    models/                 实验一参数与权重（*.joblib 未纳入 git）
    shuju/                  现场导出的 5 分钟 Excel（未纳入 git；与 models/ 是兄弟目录）
yyzj/
  config.py                从配置库构造 Config + 全部默认值
  config_store.py          中心配置库读写（faces/global_config/jobs/processes/audit_log）
  logs.py                  统一日志：控制台 + var/logs/ 轮转文件；行内路径按项目根目录截断
  maintenance.py           检修窗口与 OPC 时钟的共享纯函数
  core/
    algorithm_spec.py      算法注册表门面（实际清单在 algorithms/registry.py）
    algorithms.py          统一推理协议（Predictor）与加载入口
    data.py                按刀宽表读取、清洗、矩阵化
    quality.py             单刀数据检查规则
    history_import.py      历史 xlsx 入库（接口与 CLI 共用）
    exporter.py            从库导出标准逐刀 xlsx
    evaluate.py            MAE/RMSE/覆盖率指标与 CDF 图
    bundle.py              版本包工具（可用性判断、清理、算法识别）
    cancel.py              训练任务的协作式取消信号
    recognizer_contract.py 识别内核输入契约常量
    recognizer_spec.py     识别器注册表元数据
  storage/db.py            每面本地库：cuts / model_versions / predictions / settings / events / opc_gaps / opc_minutes / cut_anchors / numbering_state / counters
  ingest/
    opcua/client.py        OPC UA 批量读取、重连与 demo 指令节点
    opcua/loop.py          采集 → 识别器（CutTracker 子类）→ Service.ingest_cut
    opcua/clock.py         OPC 服务器时间与本地时钟的偏移
    opcua/probe.py         页面“测试连接”诊断探针
    recognizer/tracker.py  平台层 CutTracker：刀号编号、锚点、投递、state
    recognizer/plugins.py  识别器扫描与加载（recognizers/*/plugin.py）
    recognizer/registry.py 识别模型解析：面启用版本 → 识别器内置模型
    demo_pace.py           演示出刀间隔、采集周期、业务时钟推算
    mock_opcua.py          40109 mock：逐刀回放真实数据
    mock_opcua_40086.py    40086 演示 mock：40086 端口、221 架，等待 serve 开始指令后回放
  trainer/
    core.py                bootstrap、冠军/挑战者训练、版本清理、清理合成数据
    __main__.py            CLI / daemon：任务调度、自动触发、并行批次
    runner.py              算法并发槽位、worker 子进程与结果收集
    worker.py              单算法训练子进程（内部使用）
  server/
    app.py                 FastAPI 路由 + WebSocket + 静态托管 + face 参数
    faces.py               多工作面注册表与每面 Db/Service/source 运行时
    service.py             业务流水线：接入→数据检查→入库→评分→预测→推送
    hub.py                 WebSocket 连接管理、按 face 分发与背压
    jobs.py / processes.py 训练任务与子进程管理
    profiles.py            工作面配置校验、序列化与运行态合并
    opc_tasks.py           每面 OPC 采集任务启停
    heatmap.py             刀号标定热力图
    __main__.py            CLI：--host / --port / --opc-mode / --no-ingest / --config-db
web/                        Vite + Vue3 + Element Plus 大屏，构建产物 dist/ 由 serve 托管
  src/store/modules/screen.ts   实时状态中心（含 faces / faceId / 切换逻辑）
  src/views/dashboard/          顶栏、液压支架立柱压力实测/预测、工作面压力分布 3D 颜色映射、数据审核/预警抽屉、模型管理、历史数据抽屉
tests/                     pytest：配置、核心算法、多工作面、OPC mock、端到端流水线
var/                       运行期数据（不入库，可删掉重建）
  logs/                    serve.log / trainer.log（全局，行内带 face=<id>）
  faces/<face_id>/         每个面的 yyzj.db、models/、recognizer_state.json
```

代码不读取项目根目录以外的路径；所有相对路径都以项目根目录为基准解析。配置库路径可用 `--config-db` 或 `YYZJ_CONFIG_DB` 指定。

> 结构树省略各包的 `__init__.py`；`yyzj/` 与 `algorithms/` 下的其余文件按目录实际内容列出。

---

## 4. 配置参数在哪改

参数分两处：**中心配置库 `config/yyzj.db`（现场要改）** 与 **`yyzj/config.py`（代码默认值，一般不碰）**。
配置库里没写的项自动取 `yyzj/config.py` 中同名 dataclass 的默认值；键名写错时启动会打印
「未识别的配置项」警告。页面“设置 → 通用参数”是全局配置的常规编辑入口。

### 4.1 配置结构

多工作面部署分两层：

- **中心配置库 `config/yyzj.db`**：
- `global_config`：`app/paths/clean/alerts/algorithm/review/train/recognizer_train/server/lightgbm/pb_hgb/pinn` 各一段 JSON；
- `faces`：工作面基本信息、OPC、识别参数、算法开关；
- `jobs/processes/audit_log`：任务、子进程与高风险操作记录；
- 页面是唯一编辑入口；首页右上角“设置 → 通用参数”保存后需重启 `serve`。

#### 4.1.1 全局配置（设置 → 通用参数）

> 下表沿用代码里的 section 名（如 `app`、`review`），它们对应配置库 `global_config` 的一行 JSON，不是 TOML。

| 项 | 默认 | 现场是否要改 | 作用 |
| --- | --- | --- | --- |
| `[app] default_face` | `""` | 多面时可选 | 启动时默认面；空=排序后的第一个工作面 |
| `[app] opc_mode` | `all` | 单连接现场改 `active` | `all`=连接所有面；`active`=只连接当前面，切面时自动换连 |
| `[paths] var_dir` | `var` | 换盘时改 | 全局运行目录（日志等） |
| `[paths] workspaces_dir` | `var/faces` | 换盘时改 | 每个面的工作区根：`<workspaces_dir>/<face_id>/` |
| `[clean] invalid_value` | `-1.0` | 传感器约定不同时改 | 无效值；也用于数据检查 `over_range` 下界 |
| `[clean] min_valid_mpa` | `5.0` | 按现场调整 | 低于此值视为移架/未初撑，不作训练目标与预测评分 |
| `[clean] max_valid_mpa` | `60.0` | 按现场调整 | 超量程判定上限，同时出现在数据检查文案里 |
| `[alerts] warn_mpa` | `35.0` | 按矿上标准 | 预警阈值初始值；之后在大屏改，存 `settings` 表 |
| `[alerts] danger_mpa` | `38.0` | 按矿上标准 | 危险阈值初始值；必须大于 `warn_mpa` |
| `[review] default_mode` | `hybrid` | 需要默认全人工时改 | 审核模式初始值（`hybrid` / `manual`）；大屏修改后以 `settings` 表为准 |
| `[review] max_invalid_ratio` | `0.08` | 调试数据检查时改 | 无效读数占比超过该值，整刀拦截转待处理（`core/quality.py`） |
| `[review] max_over_range` | `8` | 调试数据检查时改 | 超出 `[invalid_value, max_valid_mpa]` 的读数个数超过该值，整刀拦截转待处理 |
| `[review] stuck_cuts` | `3` | 调试数据检查时改 | 连续 N 刀读数完全相同视为卡死，自动忽略该支架；设为 `1` 关闭 |
| `[review] jump_mpa` | `15.0` | 调试数据检查时改 | 与上一刀相比突变超过该值（MPa），自动忽略该支架 |
| `[review] max_excluded_ratio` | `0.15` | 调试数据检查时改 | 自动忽略支架占比超过该值，升级为整刀拦截转待处理 |
| `[review] upgrade_excluded_ratio` | `0.08` | 调试审核灵敏度时改 | 忽略占比超过该软线（仍低于 15%）时，hybrid 直接转待处理 |
| `[review] sample_rate` | `0.04` | 按现场审核能力改 | 正常刀确定性抽样进待处理的比例；0 关闭，1 全部抽样 |
| `[review] escalate_on_regression` | `true` | 需要静默回归时改 false | 连续多刀实测 MAE 高于基线时，当刀自动转待处理 |
| `[review] dev_mpa` | `4.0` | 调试偏差升级时改 | 单支架预测偏差阈值（MPa） |
| `[review] dev_supports` | `12` | 调试偏差升级时改 | 偏差支架数达到该值自动转待处理；0 关闭 |
| `[review] pending_block_alert` | `50` | 按现场审核能力改 | 待处理积压告警阈值；达到后大屏标红并推送一次告警 |
| `[algorithm] RF_LSTM` | `true` | 停用算法时改 `false` | 算法启用开关；禁用后不加载、不进大屏勾选列表，`/predict` 与 `/train` 返回“算法未启用” |
| `[algorithm] LightGBM` / `PINN` / `PB_HGB` | `true` / `true` / `true` | 停用算法时改 `false` | 新算法启用开关；同样影响大屏勾选列表与训练/预测请求 |
| `[algorithm] primary` | `RF_LSTM` | 需要换默认算法时改 | 未指定算法时使用的主算法；该算法未启用时退到第一个已启用算法 |
| `[pb_hgb] half_life` | `22.0` | 调整物理基线时改 | PB_HGB 的 EWMA 半衰期（刀）；改后需重训 PB_HGB |
| `[pb_hgb] hgb_*` | `max_iter=200` 等 | 调参时改 | PB_HGB 的 HGB 超参与分位/共形参数；改后需重训 |
| `[train] max_parallel_algorithms` | `8` | 现场机器较弱时调低 | 全局同时训练的算法进程上限；2 个面 × 4 个算法 = 8 |
| `[train] max_parallel_jobs` | `4` | 按工作面数量调 | 同时执行的面级训练任务数 |
| `[train] parallel_adaptive` | `true` | 需要强制满并发时改 `false` | 按 CPU 核数和可用内存下调实际算法并发 |
| `[train] parallel_training` | `false` | 需要默认并行时改 `true` | `true`=算法并行；`false`=同一任务内算法逐个串行训练，训练器一次只执行一个面任务（默认） |
| `[server] host` | `127.0.0.1` | 内网共享时改 `0.0.0.0` | 监听地址；非本机时会打印安全提示（无需登录，仅限内网） |
| `[server] port` | `8000` | 端口冲突时改 | 大屏与 API 端口；启动前先探测端口，被占用时直接退出并提示查找占用进程，不再先初始化工作面和训练器 |

#### 4.1.2 工作面配置（新建/OPC/历史向导，存 `faces` 表）

| 项 | 示例/默认 | 说明 |
| --- | --- | --- |
| `id` | `alz-40108-opc-prod` | 工作面唯一标识；只允许字母、数字、下划线、短横线 |
| `name` | `ALZ 40108 工作面（现场 OPC UA）` | 前端选择器显示名称，可用中文 |
| `n_supports` | `221` | 支架数；必须与历史表列数、OPC 点位数一致；与识别模型训练支架数不同时只警告 |
| `step_m` | `1.0` | 每刀推进距离（米） |
| `support_spacing_m` | `1.75` | 相邻支架间距（米/架）；宽表需录入，长表可推断 |
| `face_length_m` | `386.75` | 工作面长度；为空时按 `n_supports × support_spacing_m` 推导 |
| `history_xlsx` | `40109总推进距离矿压数据.xlsx` | 最近一次历史导入的来源文件名；仅展示，运行不依赖该文件 |
| `algorithms` | `["RF_LSTM","LightGBM","PINN","PB_HGB"]` | 该面启用的预测算法；默认四算法全选 |
| `[source] type` | `opcua` | 只允许 `opcua`（现场或 mock） |
| `[source] url` | `opc.tcp://...` | 现场 OPC UA 地址；mock 时指向本机端口 |
| `[source] namespace_index` | `2` | 现场命名空间索引 |
| `[source] timeout_seconds` | `15` | 连接/请求超时（秒） |
| `[source] security_policy` | `None` | OPC UA 安全策略；现场按服务器要求选择，非 `None` 时需要证书 |
| `[source] username` / `password` | 空 | OPC UA 登录凭据；留空表示匿名连接 |
| `[source] node_id_mode` | `string` | 当前只支持 `string`（字符串 NodeId）；`browse` 会拒绝 |
| `[source] node_id_template` | `ns={namespace};s=shields/{index}/sensor/{point_id}` | 字符串 NodeId 模板 |
| `[source] index_start/end/step` | `1 / 221 / 1` | 支架编号范围；长度必须等于 `n_supports` |
| `[source] points` | `["左前立柱压力","右前立柱压力"]` | 每个支架采集的点位中文名 |
| `[source] point_ids` | 见示例 | 点位中文名 → NodeId 后缀 |
| `[source] refresh_seconds` | `60` | 现场采集周期（秒）；mock 演示可设 1 |
| `[source] time_step_seconds` | `0` | 仅 mock/测试：每轮采集时间前进秒数；现场必须为 0 |
| `[source] demo_cut_seconds` | `0` | 仅 mock 演示面：演示出刀间隔（秒）；采集周期与业务时钟由 `yyzj/ingest/demo_pace.py` 推算 |
| `[source] demo_interval_seconds` | `0` | 仅 mock 演示面：业务刀间隔覆盖（秒）；0 = 历史刀间隔中位数 |
| `[source] minutes_keep_days` | `90` | 原始分钟证据（`opc_minutes`）保留天数；已有面不会自动改，按需手动调整 |
| `[source] tag` | `opcua` | 写入 `cuts.source`；mock 用 `mock` |
| `[recognizer] id` | `40108-20261108` | 识别器 ID，对应 `recognizers/<id>/`；40109/40086/40180 演示分别用快照识别器 |
| `[recognizer] state` | `var/faces/<id>/recognizer_state.json` | 识别状态；不同面不能共用，存相对路径 |
| `[recognizer] decision_minutes` | `5` | 判断周期（分钟），必须能整除 60，并与模型训练周期一致 |
| `[recognizer] start_cut` | `1` | 新建面的首刀相对编号；导入历史后由编号状态接管，不需要手工改 |
| `[recognizer] base_distance_m` | `0.0` | 新建面的起始累计推进距离；导入历史后从末刀距离接续 |
| `[recognizer] maintenance_start_hour/end_hour` | `8 / 16` | 检修时段（小时，左闭右开）；该时段暂停 OPC 采集与重连，到点自动恢复；`0/0` 关闭，支持跨零点 |
| `[recognizer] pressure_min/max` | `0 / 85` | 预处理压力有效范围，必须与模型训练时一致 |
| `[recognizer] fill_value` | `30.0` | 缺失压力补齐值，必须与模型训练时一致 |
| `[recognizer] threshold` | 空 | 留空使用模型内置阈值；写入会覆盖 |
| `[recognizer] min_gap_bins` | 空 | 留空使用模型内置值；候选刀最小间隔（判断周期数） |
| `[recognizer] valid_ratio_min` | 空 | 留空使用模型内置值；有效支架比例下限 |

> 工作面参数只存在 `faces` 表。页面新建时只填写名称、支架数、每刀推进、启用算法和检修窗口；
> OPC 参数在首次“配置 OPC”步骤填写；历史 xlsx 在“导入历史数据”步骤上传并直接入库。
> 结构参数（id、支架数、间距、点位）保存后不可修改；OPC 配置首次保存后页面不再提供入口；
> 历史数据每面只能导入一次；按面算法参数可在“更多操作 → 算法参数”调整。
> 新面保存后需重启 `serve` 才加载；删除面会立即停采集并从 API 隐藏。

### 4.2 yyzj/config.py 中的默认值（需要时在全局配置中修改）

改代码默认值会影响所有部署与测试；临时调整请在“设置 → 通用参数”对应 section 中修改，
保存后重启 `serve`。例如训练触发阈值在 `train` section 中把 `train_every_n_cuts` 改为 15。

> 下表用于对照代码默认值；当前工作面来源与可编辑范围以 4.1、`web/README.md` 为准。

| 分组（`yyzj/config.py`） | 关键项 | 作用 / 相关位置 |
| --- | --- | --- |
| `AppCfg` | `default_face=""`、`opc_mode="all"` | 多工作面默认面与 OPC 连接模式 |
| `FaceCfg` | `id`、`name`、`n_supports`、`step_m`、`support_spacing_m`、`face_length_m`、`history_xlsx`、`nominal_cut_minutes` | 工作面基本信息；多面时由 `faces` 表覆盖。`nominal_cut_minutes`（默认 90）只在历史表缺进刀时间时用于计算刀间隔 |
| `PathsCfg` | `var_dir="var"`、`workspaces_dir="var/faces"` | 全局运行目录与多面工作区根 |
| `SourceCfg` | `type="opcua"`、`url`、`namespace_index`、`node_id_template`、`index_start/end`、`points`、`refresh_seconds`、`time_step_seconds`、`demo_cut_seconds`、`demo_interval_seconds`、`tag` | OPC UA 数据源（现场或 mock）；只支持 opcua |
| `RecognizerCfg` | `id`、`state`、`decision_minutes`、`start_cut`、`base_distance_m`、`maintenance_start_hour/end_hour`、`pressure_min/max`、`fill_value`、`threshold`、`min_gap_bins`、`valid_ratio_min` | 切刀识别内核参数；由 `faces` 表记录覆盖；模型路径由 `recognizer/registry.py` 解析 |
| `RecognizerTrainCfg` | `min_cuts=50`、`min_days=3`、`warn_below_cuts=100`、`holdout_ratio=0.2`、`n_estimators=300`、`max_depth=18`、`keep_versions=5` | 按面识别模型训练门槛、回放切分与版本保留 |
| `AlgorithmCfg` | `RF_LSTM=true`、`LightGBM=true`、`PINN=true`、`PB_HGB=true` | 算法启用开关（`core/algorithms.py`、`server/service.py`）；禁用后不加载、不进大屏勾选列表 |
| `PbHgbCfg` | `half_life=22.0`、`hgb_max_iter=200`、`hgb_learning_rate=0.08`、`hgb_max_leaf_nodes=31`、`hgb_min_samples_leaf=40`、`hgb_l2=1.0`、`low_quantile=0.1`、`high_quantile=0.9`、`conformal_q=None` | PB_HGB 训练超参（`algorithms/pb_hgb/models.py`）；在“设置 → 通用参数 → PB_HGB”修改，改后需重训 PB_HGB |
| `ReviewCfg` | `default_mode="hybrid"`、`max_invalid_ratio=0.08`、`max_over_range=8`、`stuck_cuts=3`、`jump_mpa=15`、`max_excluded_ratio=0.15`、`upgrade_excluded_ratio=0.08`、`sample_rate=0.04`、`escalate_on_regression=true`、`dev_mpa=4.0`、`dev_supports=12`、`pending_block_alert=50` | 数据检查阈值（`core/quality.py`）、审核风险升级（`server/service.py`）、积压告警；在“设置 → 通用参数 → 审核规则”修改 |
| `TrainCfg` | `lags=5`、`train_every_n_cuts=30`、`holdout_cuts=30`、`full_retrain_hours=24`、`promote_tolerance=0.02`、`promote_min_rounds=2`、`baseline_margin=0.03`、`lstm_units=32`、`lstm_epochs=30`、`finetune_epochs=3`、`refit_epochs=2`、`batch_size=256`、`rf_trees=150`、`rf_max_depth=14`、`train_window_cuts=0`、`bootstrap_holdout_ratio=0.2`、`poll_seconds=5`、`auto_start_trainer=true`、`max_parallel_algorithms=8`、`max_parallel_jobs=4`、`parallel_adaptive=true`、`parallel_training=false` | 训练超参、候选版本推荐与并行调度（`trainer/core.py`、`trainer/runner.py`）；RF_LSTM 模型结构在 `algorithms/rf_lstm/models.py`，`lags` 会随模型包保存，改它需要重训 |
| `ServerCfg` | `allowed_origins=[]` | 跨域白名单，默认同源放行；前后端分离调试或大屏嵌到别站时再加 |

### 4.3 运行时设置（改在大屏，不在文件里）

以下值默认取全局配置 / 代码默认值；一旦在大屏修改，就以当前工作面
`var/faces/<id>/yyzj.db` 的 `settings` 表为准：

| 设置键                    | 初始来源                | 大屏位置                        |
| ------------------------- | ----------------------- | ------------------------------- |
| `review_mode`             | `[review].default_mode` | 审核抽屉（`hybrid` / `manual`） |
| `warn_mpa` / `danger_mpa` | `[alerts]`              | 顶栏「设置」→ 模型管理           |
| `train_every_n_cuts`      | `[train]`               | 顶栏「设置」→ 模型管理           |
| `algorithms`              | `[algorithm]`           | 液压面板（预测模式）勾选算法     |

**已经在大屏修改过的设置以 `settings` 表为准，改全局配置不会覆盖它们**。只有 `settings` 表中没有该键时，才使用全局配置 / 代码默认值；需要恢复默认时，删除对应 `settings` 行或直接在大屏改。`algorithms` 例外：它始终会被 `algorithm` 的启用集合过滤，禁用的算法不会因为库里的旧值重新出现在前端。

---

## 5. 大屏与接口

### 5.1 大屏

大屏地址 `http://127.0.0.1:8000/`，接口文档 `/docs`。版面为：顶栏 + 左侧 2×2 面板 + 右侧支架立柱压力数据表 + 数据审核/预警抽屉 + 模型管理对话框 + 历史数据抽屉。

| 区域 | 内容                                                                                                                                           | 数据来源             |
| ---- | ---------------------------------------------------------------------------------------------------------------------------------------------- | -------------------- |
| 顶栏 | 系统标题、工作面选择器、OPC 状态、重新演示（mock 面）、历史数据、设置菜单（数据审核 / 模型管理 / 刀号标定）、时钟；不显示版本、MAE、待处理数量（这些在模型管理或审核抽屉内） | 服务端               |
| 左上 | 液压支架立柱压力实测：各支架实测（实线）+ 预警/危险阈值线，支架数按实际数据长度确定；有 `live` 推送时按 OPC 采集周期实时刷新并标记“实时”，否则显示最近一刀已落库读数 | WebSocket 推送       |
| 右上 | 液压支架立柱压力预测：下一刀各支架预测（实线）+ 预警/危险阈值线；统计块显示“预测目标 第 N 刀”，副标题给出推进距离、基准刀与生成时间 | WebSocket 推送       |
| 左下 | 工作面压力分布实测：默认最近 100 刀 × 实际支架数（`SURFACE_WINDOW_CUTS`），x=推进距离、y=工作面长度、z=顶板压力，按参考图绘制 3D 颜色映射曲面（jet 色板、固定 0–60 MPa 色标、浅色坐标网格） | `/api/v1/surface`    |
| 右下 | 工作面压力分布预测：可在 RF_LSTM / LightGBM / PINN / PB_HGB 间切换，从当前刀之后连续预测，可在「10 刀 / 20 刀 / 30 刀」窗口间切换；x 轴为绝对推进距离，标定跳号后轴只覆盖预测刀范围（缺口刀数写入副标题），已推进的距离不画预测值                                 | `/api/v1/surface?algorithm=`    |
| 右侧 | 支架立柱压力数据表：逐支架列出当前刀实测与下一刀预测；可切换只看实测/只看预测/两者都看 | WebSocket 推送       |
| 抽屉 | 数据审核 + 预警信息（原右侧预警面板已合并）；模型管理与阈值设置由顶栏「设置」单独打开 | HTTP API + WebSocket |

- 模型管理对话框顶部显示数据源、在线版本（`算法名 vNNNN`）、近 30 刀实测 MAE（含基线）和训练陈旧度（`X 前 · 落后 N 刀`）；超过 48 小时或 60 刀显示黄色，超过 7 天或 150 刀显示红色。多个算法时版本逐条列出，陈旧度取最陈旧的一条，悬停看各自明细。顶栏不再显示这些状态。
- 液压面板（预测模式）可勾选 `RF_LSTM` / `LightGBM` / `PINN` / `PB_HGB`，支持只选 1 个或同时叠加多条预测曲线（紫 / 黄 / 青 / 绿）；选择写入 `settings.algorithms`，刷新页面保持，且与右侧支架立柱压力数据表、历史抽屉共享。
- 预测面板提供“高亮最优”开关，默认关闭（已勾选曲线同等显示）。开启后按训练留出集 MAE（`/status.algorithms[x].metrics.holdout_mae`）在已勾选算法中判定“最优”：最优曲线加粗、置顶、不透明，图例标记为 `★ 算法（最优）`；图例悬浮只显示算法完整名称与版本。预测面板不再展示 MAE 文本行，MAE 指标在“设置 → 模型管理”中查看。只有 1 条曲线或缺指标时不显示“最优”。
- 左侧 2×2 面板与右侧支架立柱压力数据表宽度比例为 **4:1**；压力表逐支架显示“实测 / 预测”，实测取当前刀、预测取下一刀，并可在实测、预测、全部三种视图之间切换。
- 顶栏“历史数据”打开历史抽屉：可按刀或按推进距离查看当前刀各支架的实测/预测/偏差，下方同步显示当前刀的实测与预测曲线，并用「上一刀 / 下一刀」逐刀浏览；表格每行「查看」按钮会弹出独立对话框显示该支架的跨刀实测曲线，可导出曲线数据，不占用当前刀曲线区域；支持支架号筛选、异常过滤、排序和 CSV 导出。刀列表覆盖到服务端当前最新一刀。
- 审核列表支持表头全选、多选；可对选中行“批量确认/批量作废”，也可对全部待处理执行“全部确认/全部作废”。单条审核仍支持忽略支架、确认/作废。
- 列表因新刀推送或重新加载而刷新时，会按刀号保留已勾选行；切换筛选条件或执行批量操作后清空勾选。
- 审核列表一行是一刀（当前工作面 `n_supports` 个支架），不是单支架；选中后在详情曲线查看该面全部支架读数。为便于不打开详情也能定位问题，“原因 / 数据情况”列显示检查文案、命中数量和“忽略 N 个”提示（悬浮可看全部支架号）。
- 待处理行显示原因标签：数据异常 / 人工复核（全部）/ 失效支架过多 / 定期抽检 / 模型误差偏高 / 预测与实际不符；定期抽检用蓝色标签，区别于故障。
- 点击待处理行时，只有“数据异常/失效支架过多”类原因会预填作废说明；定期抽检、模型误差类由审核人员自行填写。
- 审核“通过”前弹出警告框（确认/取消），确认后才把审核后的数据导入训练集；60 s 无操作自动收起抽屉。
- 模型管理由顶栏「设置」打开，支持版本列表与指标、人工上线/回滚、手动增量/全量训练、自动训练刀数、告警阈值。
- 无需登录：审核、改设置、上线模型、触发训练均可直接操作；服务只应部署在内网。
- 顶栏工作面：只有一个工作面时直接显示名称；两个及以上时显示切换器。
- 顶栏「OPC 已连接/未连接」胶囊：悬停或点击查看 `opc.tcp://IP:端口`、数据源（现场/mock）、液压支架台数、每台测点与总点位数、采集周期、最近采集时间、检修状态、本地时间 / OPC 时间 / 偏差和最近错误；状态每 5 秒刷新一次。偏差 ≥60 秒或疑似时区不一致时高亮提示，但不会写入工作面配置。
- 大屏门禁：直接访问 `/faces/<id>` 时先加载工作面列表判断是否可进入；未加载、待重启、模型缺失或训练未完成时只显示原因/进度，不建立 WebSocket、不切换服务端 OPC 连接。失败时提供“立即重试”并每 5 秒自动重试，训练完成后自动进入。
- 工作面结构参数（id、支架数、支架间距、点位）保存后不可修改；OPC 配置首次保存后页面不再提供入口，历史数据每面只能导入一次。按面算法参数可在“更多操作 → 算法参数”调整，识别模型可在“更多操作 → 识别模型”训练/启用。需要变更结构或 OPC 配置时，按当前页面能力删除工作面后重建。
- 前端静态资源由 serve 直接托管：`/assets/*` 带 hash 长缓存、`index.html` 每次校验、文本资源 gzip；重新构建后普通刷新即可生效，不需要强制刷新。
- `serve.bat` 使用 `scripts/launch.py` 守护：`serve` 收到重启请求后优雅退出（退出码 75），启动器等待 2 秒自动拉起，最多连续 5 次；直接 `python run.py serve` 不会自动重启，`POST /system/restart` 会返回 409。
- 工作面压力分布（实测）是**由支架压力估算的压力场**，不是独立的 3D 实测数据；使用最近 100 刀的实际支架数矩阵，无效读数按两侧最近有效值线性插值，避免曲面出现 0 值深坑。预测面板按所选算法绘制从当前刀之后连续 N 刀的递推曲面（N 可选 10/20/30，算法可选 RF_LSTM / LightGBM / PINN / PB_HGB）；x 轴为绝对推进距离，标定跳号后只画预测刀并在副标题标注缺口，不覆盖已推进距离。
- 前端开发与组件说明见 [`web/README.md`](web/README.md)。

### 5.2 HTTP API

前缀 `/api/v1`，无需鉴权。所有业务接口支持 `?face=<id>`；不传时使用 `default_face`。

| 方法 路径 | 说明 |
| --- | --- |
| `GET /faces`                                     | 工作面列表：配置库 + 运行态合并（`id/name/n_supports/algorithms/default/loaded/running/connected/model_ready/restart_required`） |
| `POST /faces/activate?face=<id>`                 | 切换当前工作面；`active` 模式下停止旧 OPC 连接、启动新连接；`all` 模式只更新默认面 |
| `POST /faces/{id}/opc/reconnect`                 | 手动让该面 OPC 立即重连；保留自动重连，不需要重启 serve |
| `POST /faces/validate`                           | 只校验工作面配置，返回 `errors/warnings/impact`（hot/restart_required/blocked） |
| `GET /faces/{id}/config` / `PUT /faces/{id}/config/{section}` | 按面算法参数读取/覆盖（train/lightgbm/pb_hgb/pinn/clean） |
| `GET /faces/{id}/onboarding` / `POST /faces/{id}/onboarding/retry` | 创建闭环状态与失败重试 |
| `GET /healthz`                                   | 存活检查；带 `model_loaded`、`faces`、`boot_id`、`pid`、数据目录可写性与剩余空间 |
| `GET /status?face=<id>`                          | 工作面、支架数、最新刀、当前模型（含 `age_hours` / `behind_cuts`）、`algorithms`（每个算法的版本/陈旧度）、近 30 刀实测 MAE（含基线）、待处理数、`pending_backlog` / `pending_threshold`、数据源 |
| `GET /opc/status?face=<id>`                      | OPC UA 连接概况：`connected/task_running`、`url/host/port`、`source_type/tag`、`device_type/device_count`、`points/point_count/tag_count`、`refresh_seconds`、`last_read_at`、`last_error/last_error_at`、`paused_at`、`maintenance`（窗口/暂停/手动恢复）、`clock`（本地/OPC/偏差/来源/警告） |
| `POST /opc/maintenance?face=<id>&action=resume\|auto` | 检修期间手动恢复采集 / 恢复自动暂停；任务未运行或未启用检修窗口时返回 409 |
| `POST /opc/demo/start?face=<id>`                 | 演示面进入大屏时向 mock 写入开始刀号与出刀间隔；mock 未启动返回 502 |
| `POST /opc/demo/reset?face=<id>&confirm=<id>`    | 重新演示：校验模型 → 停该面 OPC → 复位 mock → 备份 → 回滚到历史末刀（保留模型/模型版本）→ 重启采集；不重训、不重建工作面 |
| `POST /opc/test`                                 | 按传入的 OPC 参数抽查首/中/尾支架，不保存配置 |
| `GET /opc/minutes?face=<id>`                     | 最近原始分钟证据（默认保留 90 天） |
| `GET /opc/heatmap?face=<id>&hours=48&side=left`  | 刀号标定热力图；`hours` ≤168，或传 `start/end` |
| `GET /opc/decisions?face=<id>`                   | 每 5 分钟判断的 score 时间轴 |
| `GET /faces/{id}`                                | 工作面详情 + `revision` + 运行时摘要（DB 最大刀号、state）+ `recognizer`（当前识别模型与支架数警告） |
| `GET /faces/{id}/recognizer`                     | 识别模型：当前生效（内置/面版本）、支架数警告、训练门槛进度、版本列表与回放指标 |
| `POST /faces/{id}/recognizer/train`              | `{force?:bool}` 提交识别模型训练任务；trainer 子进程执行，可在 jobs 查看日志/取消 |
| `POST /faces/{id}/recognizer/{version}/activate` | 启用识别模型版本；下一个判断周期边界热加载，无需重启 serve |
| `POST /faces/{id}/recognizer/builtin`            | 回退到识别器内置模型（不可训练的识别器返回 422） |
| `GET /recognizers`                               | 可选识别器列表（扫描 `recognizers/`；加载失败的目录单独列出） |
| `POST /faces/validate-history?filename=&face_id=` | 上传历史 xlsx 只体检，不落盘不落库 |
| `POST /faces`                                    | 新建工作面；保存后需重启 `serve` |
| `PUT /faces/{id}`                                | 修改工作面；按字段矩阵热应用或返回 `restart_required`；`revision` 冲突返回 409 |
| `DELETE /faces/{id}?confirm=&delete_data=`       | 删除工作面；可同时删除 `var/faces/<id>/` |
| `POST /faces/{id}/history?filename=`             | 原始字节上传 xlsx：内存解析后**直接写入该面本地库**（`source=history`）；每面只允许一次，已有刀返回 409；不落盘 |
| `POST /faces/{id}/bootstrap`                     | 提交 bootstrap 任务（算法列表、force） |
| `POST /faces/{id}/reset`                         | 清空该面运行数据，保留配置 |
| `GET /jobs` / `GET /jobs/{id}`                   | 任务列表/详情（进度、消息、日志尾部） |
| `GET /jobs/{id}/log`                             | 任务日志尾部 |
| `POST /jobs/{id}/cancel`                         | 请求取消任务 |
| `GET /trainer` / `POST /trainer/start\|stop`     | 训练器状态与启停 |
| `GET /system/config` / `PUT /system/config/{section}` | 全局配置读写；修改后需重启 serve |
| `GET /system/logs?name=serve&lines=200`          | serve / trainer 日志尾部 |
| `POST /system/reset`                             | 清空所有工作面运行数据，保留配置库 |
| `POST /system/restart`                           | `{confirm:true, reason?}`；仅在 `serve.bat`/守护下优雅重启，否则 409 |
| `POST /predict?face=<id>&algorithm=RF_LSTM\|LightGBM\|PINN\|PB_HGB` | `{supports?, history?:[{values:[n_supports]}...]}`；不传 history 用库中最新数据，固定预测下一刀；返回的 `target_cut` / `gap_cuts` 与大屏推送同一口径（跳号标定后 = 标定的下一刀，`gap_cuts` 为缺口刀数）。`history` 支持 `RF_LSTM` / `PB_HGB`；LightGBM/PINN/PB_HGB 额外返回 80% 区间 |
| `GET /predict/latest?face=<id>`                  | 新刀到达时预先算好的下一刀预测；`series` 为每个算法的 `n_supports` 值，`missing` 记录未产出曲线的算法及原因，顶层 `values` 取主算法 |
| `GET /predictions/{cut_no}?face=<id>`            | 当初对第 `cut_no` 刀做的预测，按算法返回 `values` / `model_version` / `base_cut`；供输出面板做“同一刀实测 vs 预测”对比 |
| `GET /cuts?from_cut=&to_cut=&limit=`             | 历史刀（含审核状态）                                                                                                                                      |
| `GET /cuts/latest`                               | 最新一刀                                                                                                                                                  |
| `GET /history/cuts`                              | 历史刀列表（不含各支架读数；默认最多 20000 刀；详情复用 `/review/cuts/{cut_no}`）                                                                                           |
| `GET /history/supports/{support}?face=<id>`      | 单个支架跨刀实测压力序列（历史数据抽屉的支架曲线） |
| `GET /export?face=<id>`                          | 导出当前库全部刀为标准逐刀 xlsx，可作为新面的导入文件 |
| `GET /surface?face=<id>&limit=300&algorithm=`    | 工作面压力分布：最近 N 刀实测矩阵（刀号 × 实际支架数）+ `forecast`（所选算法从当前刀之后连续 30 刀预测，前端按 10/20/30 窗口筛选；`algorithm` 可取 RF_LSTM / LightGBM / PINN / PB_HGB） |
| `GET /review/cuts?status=pending`                | 审核列表；`approved` 同时包含已确认与自动放行                                                                                                             |
| `GET /review/cuts/{cut_no}`                      | 审核详情：本刀/上一刀原始值、问题支架、预测值（`predicted_values` 主算法 + `predicted_algorithms` 按算法字典）                                            |
| `POST /review/cuts/{cut_no}/approve`             | `{exclude_supports?:[支架号], reason?}`；不传忽略列表则保留数据检查自动忽略结果                                                                           |
| `POST /review/cuts/{cut_no}/reject`              | `{reason}`                                                                                                                                                |
| `POST /review/batch-approve`                     | `{cut_nos:[...]}` 或 `{all_pending:true}`                                                                                                                 |
| `POST /review/batch-reject`                      | `{cut_nos:[...]}` 或 `{all_pending:true, reason?}`；不传 reason 时记为“批量作废”                                                                          |
| `GET /settings`，`PUT /settings`                 | `review_mode`、`train_every_n_cuts`、`warn_mpa`、`danger_mpa`、`algorithms`（至少 1 个已注册算法）                                        |
| `GET /models?face=<id>&algorithm=`，`POST /models/{version}/activate` | 按算法的版本列表；上线/回滚（只归档同一算法的旧 active） |
| `GET /train/requests`，`POST /train`             | `{mode: finetune\|full, algorithm?: RF_LSTM\|LightGBM\|PINN\|PB_HGB}` 手动训练；PINN 与其他算法一样按当前面数据训练 |

### 5.3 WebSocket `/ws/realtime?face=<id>`

消息统一为 `{"type": ..., "ts": ..., "data": {...}}`：

| type                                | 时机               | data                                                          |
| ----------------------------------- | ------------------ | ------------------------------------------------------------- |
| `snapshot`                          | 连接建立           | 最新刀、预测（`series` + `missing`）、状态、`algorithms`、设置、最近告警 |
| `reading`                           | 每到一刀           | `cut_no, distance_m, cut_time, values[n_supports], status, qc` |
| `live`                              | 每个 OPC 采集周期  | `values[n_supports], at, cut_no`（当前刀的实时轮廓，未落库；`data=null` 表示 OPC 断开） |
| `prediction`                        | 每到一刀           | `base_cut, target_cut, target_distance_m, values[n_supports], series[], missing{}, model_version`（顶层取主算法） |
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

| 路径 | 内容 | 说明 |
| --- | --- | --- |
| `var/faces/<id>/yyzj.db` | 每面本地库 | `cuts`（每刀 `n_supports` 个读数 + 状态 + 数据检查结果）、`model_versions`（含 `algorithm`）、`predictions`（主键含 `algorithm`）、`settings`、`events`、`opc_gaps`（采集中断记录）、`opc_minutes`（原始分钟证据）、`cut_anchors`/`numbering_state`（编号锚点与水位）、`counters`（版本号等递增计数） |
| `var/faces/<id>/exports/` | 导出文件 | 命令行 `run.py export` 的落盘位置；界面「导出数据」直接下载，不落盘；导出文件由现场自行保管 |
| `var/faces/<id>/models/vNNNN/` | 每面版本包 | `rf.joblib` / `lstm.keras` / `hgb.joblib` 等，按算法不同 |
| `var/faces/<id>/recognizer_state.json` | 切刀识别状态 | OPC UA 面的候选刀、判断记录、预热窗口；不同面不能共用 |
| `var/logs/` | 全局日志 | `serve.log` / `trainer.log`；每行带 `face=<id>` |

`model_versions.meta.json` 通过 `algorithm` 区分版本类型（旧版本没有该字段时按 `RF_LSTM` 处理，不做迁移脚本；旧值 `rf_lstm` 在打开数据库时会自动改名为 `RF_LSTM`）；`predictions` 的主键是 `(face_id, target_cut, algorithm)`。旧库在首次打开时自动重建 `predictions` 并补齐 `algorithm` 列（历史预测全部归到 `RF_LSTM`）。

`cuts.status`：`pending` 待处理 / `approved` 已确认 / `auto_approved` 自动放行 / `rejected` 已作废。
只有前三种中的通过态参与训练。

`cuts.source`：`history` 上传的历史导入（一律 `auto_approved`，不进审核队列） /
`opcua` / `mock` 实时采集 / `sim` 仿真。`delete_cuts_by_source()` 可精确清掉某一来源，
不影响其他刀。

`opc_minutes`：每面每分钟一行，按 `source.minutes_keep_days`（默认 90 天）定期裁剪；
主键是整分钟（同分钟多轮采集按 upsert 覆盖），用于核对漏检/误检。

`model_versions.status`：`active` 当前在线 / `candidate` 已通过但等待下一轮确认或人工上线 / `archived` 历史版本（可回滚）/ `rejected` 未上线（只保留数据库记录，不生成模型目录）。

---

## 7. 实施结果、限制与待确认

### 7.1 已验证结果

- v0001 使用 40109 前 337 刀训练、后 85 刀测试：MAE **3.30 MPa**、RMSE 4.57 MPa，相对误差 <10% 占 61.4%、<20% 占 89.3%；“沿用上一刀”基线 MAE 3.87，支架均值基线 3.51。
- 单次训练约 30 s，推理 3 刀约 0.2 s；训练与预测分离，训练期间预测照常输出。
- 旧 SQL 仿真器已移除；本地验收统一使用 OPC UA mock（40109 / 40086 / 40180），mock 只回放真实数据（40180 的 951–1000 停机段是唯一合成数据）。
- 多工作面联调：`/api/v1/faces`、`?face=`、`/ws/realtime?face=`、前端选择器、每面独立 DB/模型均已验证。
- OPC UA mock：逐刀回放 40109 第 401–422 刀真实压力，识别、入库、WebSocket、算法预测、审核和训练数据链路均正常（2026-11-18 联调：22 刀刀号连续，每刀四算法预测齐全）；刀号标定可用。
- 联调覆盖：OPC mock + serve + trainer 同时运行，新刀实时推送；数据检查、忽略支架、确认/作废、批量确认/作废、模型上线/回滚与大屏热加载均在浏览器中验证。
- 当前测试：`pytest` **259 passed, 1 skipped**；前端 `npm run test` **86 passed（15 个测试文件）**，`npm run typecheck` / `build` 通过（2026-11-21）。测试覆盖无未来信息泄漏、推理窗口一致性、清洗与数据检查规则、数据检查拦截/忽略分流、审核风险升级（定期抽检/失效支架占比/模型误差/预测偏差）、批量作废、审核流与积压标记、连续两轮上线、版本清理保留 `meta.json`、多工作面配置、OPC mock 联通与地址空间、左右压力独立性、首/中/尾探针、HTTP/WS、历史数据接口与 purge-sim、演示回滚、静态资源缓存/压缩、旧库迁移中断恢复与 `created_at` 两种格式。
- 阶段 1–4 已完成；OPC UA 接入与多工作面已完成；现场 OPC UA 地址、点位、模型精度和 Windows 服务化部署仍待现场确认。

> 早期门限为验证 10–20 刀、单轮通过即上线，实测几分钟内连续更替多个版本；因此改为 30 刀触发、30 刀验证、连续两轮通过、至少优于基线 3%。阈值与状态机见 2.6 节。

### 7.2 已知限制

- **融合系数不稳定**：RF/LSTM/上一刀三路线性融合的系数偶有波动；改进方向（消融实验等）记录在 `TODO.md` 第 1 条，在完成前不要靠放宽 `promote_tolerance` 让新版本通过。
- **风险升级可能放大噪声**：`escalate_on_regression=true` / `dev_supports>0` 会把模型噪声变成待处理量；若现场审核能力不足或融合稳定性未结论，可临时设 `escalate_on_regression=false`、`dev_supports=0`，仅保留失效支架占比与定期抽检。
- **多步预测不对外**：只有 horizon=1 有训练目标和验收；h2–h5 仅供离线研究，误差只增不减，不能作为产品承诺。
- **工作面压力分布是估算场**：实测曲面由支架压力沿工作面长度插值得到，不是独立的 3D 实测数据；预测曲面按所选算法（RF_LSTM / LightGBM / PINN / PB_HGB）从当前刀之后连续递推（默认 30 刀，可切换 10/20/30 刀），不覆盖已推进距离。
- **无鉴权**：审核、设置、训练、模型上线接口均无登录，服务只能部署在内网。
- **单 worker**：WebSocket 广播只在单 uvicorn worker 内有效；多机/多 worker 需要 Redis pub/sub。
- **版本增长**：mock 演示默认 30 s / 10 s 一刀，按 30 刀触发训练会较快生成多个版本；现场真实数据间隔以小时计，增长会慢得多。旧版本由 `prune_versions` 清理，只保留 `meta.json`。
- **切刀模型支架数**：默认识别器 `40108-20261108` 的内置模型按 221 架训练；其他支架数的面只提示“识别精度未验证”，不阻止运行。按面训练后精度才对该面有保证；mock 回放结果不代表现场计刀精度。
- **工作面配置热应用**：`PUT /faces/{id}` 会区分 hot / restart_required / blocked；OPC 地址、采集周期等可热应用，结构参数和部分识别参数需要重启或直接拒绝。页面不暴露 OPC 配置编辑入口，现场变更通常按删除重建处理。
- **bootstrap 粒度**：命令行 `bootstrap` 每次只训练一个算法；页面“开始训练/重新训练”会把该面启用的算法作为一个批次提交，按串行/并行配置执行。
- **日志位置**：`serve` / `trainer` 当前写全局 `var/logs/`，行内带 `face=<id>`；每面工作区的 `logs/` 目录尚未单独写入。

### 7.3 待现场确认

- 现场 OPC UA 地址、命名空间索引、字符串 NodeId 模板、点位名称与映射、支架编号范围、刷新周期。
- 预警/危险阈值（当前默认 35 / 38 MPa）是否符合矿上标准。
- 审核操作的留痕方式（当前统一记为“大屏”，不区分审核人员）。
- 现场是否有人按速度处理审核队列（决定 `hybrid` 能否长期维持）。
- 是否存在 InSAR / 光纤 / FBG 数据源的接入计划（若有，再新增面板；工作面压力分布已用支架压力恢复）。
- 现场部署方式（Windows 服务/开机自启）与网络、磁盘、备份策略。
