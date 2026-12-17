# 独立授权程序（issuer）

授权人员用于给现场机器码生成授权序列号的独立程序。**不包含业务代码与 `.pyd`**，
也不需要现场部署包。打包产物 `packages\issuer-yyzj-<时间戳>.zip` **里面只有一个 `yyzj-issuer.exe`**。

## 解压后如何运行

1. 把 `issuer-yyzj-<时间戳>.zip` 解压到任意目录（路径可含空格），目录内只有 `yyzj-issuer.exe`。
2. 双击 `yyzj-issuer.exe`，窗口提示 `机器码：`。
3. 粘贴现场 `machine-code.bat` 输出的 `YYZJ-MC-...` 机器码后回车。
4. 屏幕显示 `序列号：YYZJ-...`，同时在 exe 同目录写入 `serial.txt`；按回车退出。
5. 把整串 `YYZJ-...` 发给现场激活；`serial.txt` 用完删除。

- **不需要命令行参数，也没有子命令**（exe 不含 keygen/import/clean）。
- **不需要 Python、pixi 或 cryptography**：exe 由 Nuitka 打成单文件，内置运行环境。
- 一个序列号对应一台机器，换硬件需重签；改一个字符即验签失败。

## 私钥与保管

- 私钥 `issuer\private.pem` 在**编译 exe 时内嵌进程序**，交付目录里不再单独放 `private.pem` / `public.pem`。
- **`yyzj-issuer.exe` 本身就是授权凭据**，拿到它的人都能生成授权序列号；必须妥善保管、不得泄露、不得发给现场或无关人员，不能放在共享目录、聊天或邮件中。
- 源码开发机上的 `issuer\private.pem` 同样必须保密；开发机源码工具 `private-key.bat clean`（零写删除工作副本）只是可选清理，不是必须步骤。
- 私钥丢失且没有离线备份时，只能重新 `keygen` 并重编现场 `.pyd`、重编授权 exe，所有现场需要重新激活。

## 开发机操作（不进独立授权包）

独立授权包只含 exe；下面的脚本都在源码仓库 `issuer/` 内，供开发人员生成/轮换密钥与源码授权使用：

```bat
rem 首次或密钥轮换时生成密钥对（覆盖 private.pem / public.pem；可直接双击运行）
issuer\keygen.bat

rem 从离线介质导入已有私钥（核对与 public.pem 成对）
issuer\private-key.bat import <private.pem 路径>

rem 可选：清理工作副本私钥
issuer\private-key.bat clean

rem 在开发人员源码仓库里授权（非独立 exe 流程）
issuer\license-tool.bat issue --machine <机器码> --out serial.txt
```

重新编译纯授权 exe（把 `private.pem` 内嵌进去）：

```bat
tools\build-issuer-exe.bat
```

底层脚本是 `tools\build_issuer_exe.py`（Nuitka 已随 `pixi.toml` 安装）；产物为
`build\issuer-exe\yyzj-issuer.exe`。也可直接双击根目录 `build-packages.bat`，一键完成 pyd 编译、授权 exe 编译与 deploy/issuer 两个包的打包，并打印路径/SHA256。

**改密钥或轮换后必须重新打授权包（以及重编 pyd、重打 deploy 包）**，旧 exe 用旧私钥授权，新现场包不认。

## 环境要求

- 仅运行打包后的 `yyzj-issuer.exe`：Windows 64 位，无其他依赖。
- 仅在源码仓库运行 `issuer/*.bat` / `*.py` 时需要 Python 3.10+ 与 `cryptography`（仓库内自动用 `.pixi\envs\default\python.exe`）。
- 仅编译 exe 时需要 Nuitka（`pixi install` 已含 `nuitka==4.4.3`）与 Build Tools for Visual Studio（`https://aka.ms/vs/stable/vs_BuildTools.exe`，勾选「使用 C++ 的桌面开发」工作负载）。
