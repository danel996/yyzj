# 工作面 profile 使用说明

1. 复制需要的示例到 `configs/faces/`：

   ```bat
   copy configs\faces.example\alz.toml configs\faces\alz.toml
   copy configs\faces.example\alz_mock.toml configs\faces\alz_mock.toml
   ```

2. 修改现场参数：`id`、`name`、`n_supports`、`step_m`、`history_xlsx`、`[source]`、`[recognizer]`。
3. 新增工作面 = 新增 `configs/faces/<新id>.toml`，不需要改代码或 `config.toml`。
4. 指定 profile 目录：

   ```bat
   python run.py serve --faces-dir D:\yyzj-config\faces
   ```

   或设置环境变量 `YYZJ_FACES_DIR`。

5. 本地 mock 演示：

   ```bat
   sim.bat --face alz_mock
   serve.bat
   ```

   注意：`alz_mock` 与 `alz` 使用不同 id，数据互不影响。

6. 现场数据未到位前，切刀识别模型只能做回放/合成验证；不要为了“有输出”而调低阈值或改判定规则。
