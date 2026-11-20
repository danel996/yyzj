# CLAUDE.md

液压支架立柱压力监测与预测系统：OPC UA 实时读支架压力，识别新进刀，用四个算法预测每架**下一刀**压力，大屏对比实测与预测。现场为 Windows 离线机，整目录拷贝部署。

## 环境与命令

- 只用项目自带解释器 `.pixi/envs/default/python.exe`（Python 3.10.9）。`.bat` 不回退到系统 python。
- 所有命令走 `run.py`（只依赖标准库，业务模块在命令内部导入）：

```bat
.pixi\envs\default\python.exe run.py check        # 环境自检
.pixi\envs\default\python.exe run.py test [args]  # = python -m pytest -q tests [args]
.pixi\envs\default\python.exe run.py serve        # API + WS + 大屏 http://127.0.0.1:8000/
.pixi\envs\default\python.exe run.py sim          # OPC UA mock（opc.tcp://127.0.0.1:40109，40109 172 架）
.pixi\envs\default\python.exe run.py trainer once --face <id> --mode full
opcua_mock_server_40086.bat                      # 40086 演示 mock（40086 端口，221 架，等待 serve 开始指令）
```

- 单个测试：`run.py test tests/test_opc_loop.py -k <name>`。测试用临时 var 目录和小模型，见 `tests/conftest.py`、`tests/_util.py`。
- 前端（`web/`，Vite 8 + Vue 3.5 + Element Plus + Pinia + ECharts）：`npm --prefix web run dev|build|typecheck|test`；`npm run check` = typecheck + vitest + build。dev 服务器把 `/api`、`/ws` 代理到 `127.0.0.1:8000`。产物 `web/dist` 由 FastAPI 托管。
- 所有命令支持 `--config-db <path>`，默认 `config/yyzj.db`。

## 架构

- **配置**：中心配置库 `config/yyzj.db`（`yyzj/config_store.py`：faces、face_config、global_config、jobs、processes、audit_log）。`yyzj/config.py` 合并为 `Config` dataclass：代码默认值 < global_config < overrides。**不再读任何 TOML**，旧 TOML 相关文档段落已过时。
- **每面业务库**：`var/faces/<id>/yyzj.db`（`yyzj/storage/db.py`：cuts、predictions、model_versions、opc_minutes、cut_anchors、numbering_state 等；打开时只比对列名，结构不一致直接报错，不做迁移）。模型版本也在面工作区下。`var/` 是运行数据，可删掉重建，不入库。
- **服务** `yyzj/server/`：`app.py` 是 FastAPI，路由前缀 `/api/v1`，WebSocket `/ws/realtime`（校验 Origin 与 Host 同源）。多数接口用 `?face=<id>` 选面（`face_dep`，缺省 `default_face`）。`faces.py` 的 `FaceRegistry`/`FaceRuntime` 管多面运行；`service.py` 管预测、审核；`processes.py` 管 trainer 子进程；`opc_tasks.py` 管 OPC 任务，`opc_mode` 为 `all` 或 `active`。重启请求时 serve 以退出码 75 退出，`scripts/launch.py` 重新拉起。
- **接入** `yyzj/ingest/`：`opcua/`（client、clock、loop、probe）轮询 OPC，`recognizer/` 是平台层（`tracker.py` 的 `CutTracker` 管刀号/锚点/state，`plugins.py` 扫描识别器，`registry.py` 解析“面启用版本 → 识别器内置模型”）；具体判刀在顶层 **`recognizers/<工作面号-日期>/`** 插件里（`40108-20261108` 为现场 40108 压力特征 + 内置模型、可按面训练；`40086-20261108` 为 40086 演示的逐刀快照、无模型；`40109-20261108` 为 40109 演示的逐刀快照、无模型），面配置 `recognizer.id` 选择，新增/替换按 `docs/识别器接入指南.md`。面专用版本在 `var/faces/<id>/models/recognizer/<识别器ID>/vNNNN/`，启用后在判断周期边界热加载。`mock_opcua.py` 是 mock 服务器：**只逐刀回放真实数据**（`datas/40109mock_401-422刀.xlsx`），不造数据；历史前 400 刀见 `datas/40109历史_1-400刀.xlsx`，由 `scripts/split_40109.py` 从原总表拆出。`mock_opcua_40086.py` 是 40086 **演示** mock（数据取自现场 40108 总表）：默认 `opc.tcp://127.0.0.1:40086`、221 架、回放 `datas/40086mock_1001-1025刀.xlsx`；启动后**等待 serve 开始指令**，默认每刀 10 秒，SourceTimestamp 写当前墙钟，业务时间由 serve 的 `demo_pace` 统一推算；不 import `mock_opcua`、不读配置库、不受 serve 启停。其历史前 1000 刀见 `datas/40086历史_1-1000刀.xlsx`，由 `scripts/split_40086.py` 拆出。
- **训练** `yyzj/trainer/`：`core.py`（预测模型 bootstrap、train_once、晋升、版本清理），由 serve 管理的子进程执行，不阻塞大屏；识别模型训练走同一 jobs 队列（`kind=recognizer`）。
- **算法插件**：统一放在 `algorithms/` 包下的 `rf_lstm/`、`lightgbm/`、`pinn/`、`pb_hgb/`，各自实现 `plugin.py` 统一接口，并在 `algorithms/registry.py` 登记。新增算法按 `docs/算法接入指南.md` 做，平台代码不写 if/elif。各算法包可独立开发（自带 pixi.toml），嵌套的 `algorithms/*/.pixi/` 不入库。
- **前端**：`web/src/views/faces/`（工作面列表、新建、OPC、导入、训练对话框）和 `web/src/views/dashboard/`（大屏）。API 封装在 `web/src/api/`，状态在 `web/src/store/modules/screen.ts`。

## 约定

- 代码注释、文档、提交信息用中文。界面用词以 `docs/界面术语表.md` 为准：待处理、数据检查、忽略、自动放行、现场已推进到。
- `.bat` 只用 ASCII，不用 label/goto，先 `chcp 65001`，通过 `scripts/launch.py` 启动以便 Ctrl+C 结束整棵进程树。
- Windows 控制台输出统一 UTF-8。
- 首次部署流程：新建工作面，然后配置 OPC，然后导入历史，最后训练。历史 xlsx 每面只导入一次，直接写入面库，不保留副本。四算法全部训练完成前，大屏门禁禁止进入。
- 创建后，工作面几何参数（支架数、间距）不可改。
- 三个预设场景：40108 现场（221 架，1.0 m/刀，192.168.54.22:60020，60 s，识别器 `40108-20261108`）、40086 演示（221 架，1.0 m/刀，mock 127.0.0.1:40086，快照识别器 `40086-20261108`）、40109 演示（172 架，0.865 m/刀，mock 127.0.0.1:40109，快照识别器 `40109-20261108`）。
- 40086 mock 与其他 mock 独立：无参数启动后等待 serve 开始指令；大屏进入 40086 演示面后 serve 写入开始刀号/出刀间隔，mock 从第 1001 刀回放，每刀 10 秒。业务时钟由 serve 的 `demo_pace` 统一推算；40086 mock 不自己加速、不占用现场 40108 的面编号。
- 待办与决策记录在 `TODO.md`；运行说明在 `README.md` 和 `docs/现场与Mock运行.md`。

## 文档与参考目录

- 文档索引：`docs/README.md`；现场操作、演示、历史入库、识别器/算法接入、界面用词分篇维护。
- `datas/`：原始历史宽表与 mock 回放数据；`packages/`：打包输出；两者都是运行/交付数据，非任务要求不要改动原始 xlsx。
- 不再有 `alz-opc-ua/` 和 Excel 版识别程序目录；OPC 诊断统一走页面“测试连接”或 `yyzj/ingest/opcua/probe.py`。
