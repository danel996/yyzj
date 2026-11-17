# 现场与 Mock 运行

> 配置在 `config/yyzj.db`，页面是唯一主入口；不再复制 TOML，也不再用 `bootstrap.bat` / `trainer.bat` / `reset.bat`。
> OPC mock 是独立程序 `opcua_mock_server.bat`，和现场 OPC 服务器一样需要提前启动。

## 1. 启动

1. 双击 `serve.bat`。
2. 浏览器打开 <http://127.0.0.1:8000/>，看到工作面列表。
3. 首次为空，点“新建工作面”。

工作面名称建议：`<矿名>-<工作面>-<数据源>-<环境>`，例如 `alz-40180-opc-prod`、`alz-40109-opc-mock`。
工作面 id 由系统生成（`face-0001` 递增），不需要手工填写。

## 2. 新建工作面（现场）

1. 首页点“新建工作面”，先选“使用场景”：
   - **ALZ 现场（221 架）**：`n_supports=221`、每刀 `1.0 m`、OPC `opc.tcp://192.168.54.22:60020`、`60 s`；与 `alz-opc-ua/03-opcua-client-demo.py` 的现场契约一致。
   - **40109 回放（172 架）**：`n_supports=172`、每刀 `0.865 m`、OPC `opc.tcp://127.0.0.1:4890`、`1 s`；用于本地 mock。
   选场景后仍可手工修改支架数和每刀推进。填写名称，选择启用算法（默认四算法全选 RF_LSTM / LightGBM / PINN / PB_HGB），按需设置检修窗口（关闭即 0/0）。工作面 id 由系统生成，保存后身份与结构参数锁定。
2. 卡片上点“配置 OPC”：预设已带出现场地址、命名空间、NodeId 模板、支架范围、点位后缀和采集周期；先“测试连接”。测试会抽查首/中/尾支架，并显示命名空间、数据类型、源时间和逐点结果。通过后保存。OPC 参数保存后同样锁定，需要变更只能删除工作面后重建。
3. 保存 OPC 后点顶部“重启 serve”加载工作面；页面会显示重启进度，恢复后自动刷新。这是首次部署唯一一次整机重启。
4. 卡片出现“导入历史数据”后上传该面历史 xlsx；系统识别支架数与刀数，保存后自动打开训练对话框，**不会立即开始训练**，确认训练方式后手动点击“开始训练”。
5. 训练任务由 serve 自动拉起训练器；同一工作面的四个算法会并行训练，两个面同时训练时按 `[train]` 的并发上限并行。训练对话框可切到“串行”（默认），同一工作面的算法逐个训练。卡片显示“训练中 i/N · 查看 →”，点“后台运行”只关闭对话框，任务继续。
6. 所选算法全部就绪后，顶部“进入大屏”可用；未就绪时按钮禁用并悬停提示原因。

> 工作面不存在“编辑配置”入口：新建、OPC、历史数据、训练参数保存后均不可修改，只能删除后重建。

## 3. Mock 演示（40109）

40109 已采完，没有后续数据；演示时由 mock 把历史逐刀表当作实时 OPC 数据回放。

1. 双击 `opcua_mock_server.bat` 并保持窗口运行；监听 `opc.tcp://127.0.0.1:4890`、172 台支架、固定 1 秒/刀（仅测试加速）。
2. 双击 `serve.bat`；在页面新建工作面，选择“40109 回放（172 架）”预设，或进入已有的 40109 工作面。
3. 卡片上“配置 OPC”确认地址为 `opc.tcp://127.0.0.1:4890`，测试连接通过后保存，再点顶部“重启 serve”。
4. 卡片“导入历史数据”上传 40109 xlsx，点“保存并进入训练”；在训练对话框确认并行/串行（默认串行）后手动点“开始训练”，等待训练任务和全部算法就绪。
5. 顶部“进入大屏”查看实时读数、预测和 3D 曲面。
6. 422 刀回放结束后 mock 进程退出；重新双击 bat 可再次回放。

mock 的地址空间与现场一致：`Alz液压支架/{支架号}/传感器/{点位}`。默认只建两个契约压力点（左前/右前），左右压力独立生成，不再共用同一个值。

### 3.1 验证 mock 与现场格式一致

mock 固定回放 40109 数据（172 架），固定 1 秒/刀，只保留 `--port` 和 `--host` 两个参数：

```bat
opcua_mock_server.bat
```

用 demo 验证格式时，把范围限制在 172 架：

```bat
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 --start 1 --end 172 check
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 --start 1 --end 3 read --no-csv
.pixi\envs\default\python.exe alz-opc-ua\03-opcua-client-demo.py --url opc.tcp://127.0.0.1:4890 discover
```

说明：

- mock 只对应 40109 数据；ALZ 221 架现场直接连真实 OPC 服务器，不用 mock 模拟 221 架。
- 固定 1 秒/刀只用于本地测试，约 7 分钟回放完，不代表现场 60 秒刷新周期；NodeId、namespace、String 类型和地址空间不变。
- 需要让其他机器连接时加 `--host 0.0.0.0`。

## 4. 进入大屏

- 入口在首页右上角“进入大屏”，不在工作面卡片上；多个可进入工作面时，右侧下拉可选择。
- 直接访问 `/faces/<id>` 也会经过门禁：未加载、待重启、模型缺失或训练未完成时只显示原因和进度，不建立实时连接；条件满足后自动进入。
- 大屏顶栏“← 返回首页”回到工作面列表；顶栏工作面选择器可切换到其他已就绪工作面。
- 一个 `serve` 默认 `opc_mode=all`，会连接所有已加载工作面；需要省资源可在首页“设置 → 应用 app”把 `opc_mode` 改为 `active`，保存后重启 serve。

## 5. 运维

- 最近任务 / 系统自检：首页底部运维带显示最近 5 条任务、serve/训练器/数据目录自检结果，点“查看日志”可切换查看 serve 与训练器日志（最近 200 行）。
- OPC 重连：卡片“更多操作 → 重连 OPC”让该面立即重连，不需要重启 serve；连接类错误后台每 5 秒自动重试，未连接时首页按 5 秒刷新状态。
- 训练任务：在卡片的“训练模型”对话框查看进度、取消任务、重新训练；训练器未运行时对话框提供“启动训练器”。`serve` 启动时默认自动拉起训练器。
- 通用参数：首页右上角“设置”打开，按 section 编辑 JSON 并保存；保存后提示需重启 serve 生效，重启入口在顶部栏。
- 清空某面运行数据：页面不提供一键清空。需要时先停止 serve，再执行
  `.pixi\envs\default\python.exe run.py reset --face <id>`（配置保留，运行数据/模型版本/日志清空）。
- 清空全部运行数据：停止 serve 后执行 `.pixi\envs\default\python.exe run.py reset`。
- 对话/弹窗中的取消、后台运行只影响界面，不会停止已提交的训练任务；要停止请用“取消任务”。

## 6. 验证

```powershell
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/healthz' | ConvertTo-Json
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/faces' | ConvertTo-Json -Depth 4
Invoke-RestMethod 'http://127.0.0.1:8000/api/v1/status?face=<id>' | ConvertTo-Json -Depth 4
```

确认：

- `/healthz` 返回 `ok=true` 与新的 `pid/boot_id`；
- `/faces` 返回工作面及 `loaded/running/connected/model_ready/training`；
- 页面“测试连接”抽查首/中/尾支架，命名空间为 `ns=2`，数据类型为 `String`，逐点状态为 `Good`；
- 现场 demo 的 `check` 对 1、111、221 号支架全部返回 `[ OK ]`；
- 大屏有实时读数/预测；
- 未完成训练时直接访问 `/faces/<id>` 只显示门禁原因，完成后自动进入；
- `var\logs\serve.log` 无未解释的 ERROR/Traceback。

## 7. 停止

- `serve`：控制台 `Ctrl+C`；守护重启由 `serve.bat`/`scripts/launch.py` 处理。
- trainer 子进程随 `serve` 退出；可在“训练任务”对话框中取消任务。
- mock 是独立窗口，直接关闭 `opcua_mock_server.bat` 窗口即可。
- 现场 OPC UA server 由现场系统管理。
