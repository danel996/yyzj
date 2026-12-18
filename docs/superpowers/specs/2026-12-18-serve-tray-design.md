# serve.bat 托盘启动器设计

## 意图

现场双击 `serve.bat` 不再弹出黑色控制台，通知区留一个图标；从图标可打开大屏、重启 serve、退出服务。

## 目标

- `serve.bat` 改为调用 `.pixi\envs\default\pythonw.exe scripts\serve_tray.py %*`，无控制台窗口。
- `scripts/serve_tray.py` 用 ctypes 建隐藏窗口 + `Shell_NotifyIconW`，不新增依赖。
- 子进程仍是原样 `scripts\launch.py ... -- run.py serve %*`；Job Object 与退出码 75 守护逻辑不动。
- 子进程的 `stdout/stderr` 写入 `var\logs\serve-console.log`——原黑窗里的 `print` 不能消失。
- 托盘菜单三项：打开大屏 / 重启 serve / 退出。重启 = 结束子进程再拉起；页面触发的 75 重启仍由 `launch.py` 自己处理。
- 图标 tooltip 显示运行中/已停止；子进程意外退出时气泡提示一次，不自动重启。
- 命名互斥防重复启动；再次双击静默退出。

## 非目标

- 不改 `serve` 服务本体。
- 不加开机自启。

方案 B（追加）：用 Nuitka 把同一份托盘逻辑编成 `yyzj-tray.exe`（`--onefile --windows-console-mode=disable`），放 deploy 包根双击启动，不依赖 `bat`/`pythonw` 路径。exe 内的 `ROOT` 取 `sys.executable` 所在目录，`launch.py` 在 deploy 里自动改取 `.pyc`。

## 约束

- 只用标准库；deploy 包直接启动 `yyzj-tray.exe`，不依赖 `pythonw.exe` 路径。
- deploy 包中 `scripts/*.py` 会被编译成 `.pyc`，`scripts/package.py` 的 `rewrite_bat_entries` 需认识新入口。

## 改动文件

- 新增 `scripts/serve_tray.py`
- 修改 `serve.bat`
- 新增 `tools/build_tray_exe.py`（由 `build-packages.bat` 调用，无单独 bat）
- 修改 `scripts/package.py`（`entries` 增加 `scripts\serve_tray.py`；deploy 复制 `yyzj-tray.exe`）
- 修改 `scripts/build_packages.py`（构建链加入托盘 exe）
