# serve.bat 托盘启动器 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 双击 `serve.bat` 不再弹黑窗，通知区图标提供打开大屏 / 重启 serve / 退出，服务守护逻辑仍由 `scripts/launch.py` 负责。

**Architecture:** 新增 `scripts/serve_tray.py` 作为托盘宿主，用 ctypes 创建隐藏窗口和 `Shell_NotifyIconW` 图标；它用 `pythonw.exe` 启动，spawn 原有 `scripts/launch.py` 子进程并把子进程输出重定向到 `var/logs/serve-console.log`。`serve.bat` 改为调用该脚本；`scripts/package.py` 的 bat 入口改写列表加入新脚本。

**Tech Stack:** Python 3.10.9（pixi 环境）/ Windows ctypes（user32、shell32、kernel32）/ `pythonw.exe` / pytest

**Spec:** `docs/superpowers/specs/2026-12-18-serve-tray-design.md`

## Global Constraints

- 只用标准库；禁止新增 pystray / pywin32 等依赖。
- 子进程命令必须与现有 `serve.bat:21` 完全一致：`--restart-exit-code 75 --max-restarts 5 --restart-delay 2 -- run.py serve %*`。
- 子进程环境设 `YYZJ_NO_CONSOLE_LOG=1`（`yyzj/logs.py:25`），关闭 serve 自己的 StreamHandler，避免与重定向日志重复。
- 解释器固定 `ROOT/.pixi/envs/default/python.exe`，宿主为同目录 `pythonw.exe`；找不到时报错退出，不回退系统 Python。
- 菜单 ID 从 1 起编号：1=打开大屏，2=重启 serve，3=退出。
- 单实例用命名互斥 `yyzj-serve-tray`（会话内命名空间，避免 `Global\` 需要管理员特权）；第二次启动直接返回 0，不弹窗、不写日志。

## Review Focus

1. 子进程输出丢失 → `stdout/stderr` 必须落到 `var/logs/serve-console.log`，且父进程先建目录。测试：`tests/test_serve_tray.py::test_child_command` 校验命令参数和日志文件路径。
2. 菜单"重启"变成"启动第二个服务" → 必须先结束旧子进程并等待退出，再拉起。测试：`tests/test_serve_tray.py::test_restart_stops_before_start`（用 mock 替身验证顺序）。
3. 页面"重启 serve"（退出码 75）不能再被托盘重复拉起 → 托盘不监控退出码 75，只在子进程意外死亡时提示。测试：`tests/test_serve_tray.py::test_no_auto_respawn_on_exit_75`。
4. 重复双击导致两个托盘图标 → 互斥获取失败必须静默返回。测试：`tests/test_serve_tray.py::test_single_instance_guard`（mock `CreateMutexW`）。
5. deploy 包里 `serve.bat` 仍指向 `.py` 源码而源码已被删除 → `scripts/package.py:230` 的 `entries` 必须包含新脚本。测试：`tests/test_serve_tray.py::test_package_entry_registered`。

---

### Task 1: 纯逻辑辅助函数与单元测试

**Files:**
- Create: `scripts/serve_tray.py`（本任务只写辅助函数与常量，GUI 部分留到 Task 2）
- Create: `tests/test_serve_tray.py`

**Interfaces:**
- Consumes: Python stdlib；`sys.path` 注入 `scripts/` 后 `import serve_tray`。
- Exports:
  - `ROOT: Path`
  - `PYTHON: Path` = `ROOT/.pixi/envs/default/python.exe`
  - `CONSOLE_LOG: Path` = `ROOT/var/logs/serve-console.log`
  - `MENU_OPEN, MENU_RESTART, MENU_EXIT = 1, 2, 3`
  - `child_command(args: list[str]) -> list[str]`
  - `option_value(args: list[str], name: str) -> str | None`
  - `dashboard_url(args: list[str]) -> str`

**Steps:**
- [ ] 写 `tests/test_serve_tray.py`：`test_child_command` 断言参数顺序含 `--restart-exit-code 75 --max-restarts 5 --restart-delay 2 -- run.py serve`，且 `args` 原样追加。
- [ ] 运行 `python -m pytest tests/test_serve_tray.py -q` 确认失败（模块不存在）。
- [ ] 在 `scripts/serve_tray.py` 实现上述常量与辅助函数；`dashboard_url` 取 `--port`，缺省时用 `load_config(ConfigStore(option_value(args,"--config-db"))).server.port`，失败回退 8000。
- [ ] 运行测试确认通过。
- [ ] 提交。

### Task 2: 托盘宿主与子进程生命周期

**Files:**
- Modify: `scripts/serve_tray.py`

**Interfaces:**
- Consumes: Task 1 的常量与辅助函数；ctypes `user32` / `shell32` / `kernel32`。
- Exports:
  - `class TrayApp`：方法 `start_child()`、`stop_child()`、`restart()`、`set_tip(text)`、`notify(title, text)`、`run()`。
  - `acquire_single_instance() -> bool`
  - `main(argv: list[str] | None = None) -> int`

**Steps:**
- [ ] 写测试 `test_restart_stops_before_start`、`test_no_auto_respawn_on_exit_75`：`TrayApp` 的 `start_child` / `stop_child` 用 mock 替换，断言重启顺序、退出码 75 不触发新子进程。
- [ ] 运行测试确认失败。
- [ ] 实现 `TrayApp`：
  - `start_child()`：`CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)`；以追加、行缓冲方式打开文件；`subprocess.Popen(child_command(args), cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, env={**os.environ, "YYZJ_NO_CONSOLE_LOG": "1"})`。
  - `stop_child()`：`terminate()`，最多等 5 秒，超时 `kill()`。
  - `restart()`：`stop_child()` 后 `start_child()`。
  - 隐藏窗口：`WNDCLASSW` + `RegisterClassW` + `CreateWindowExW(HWND_MESSAGE, ...)`；WndProc 用 `WNDPROC` 回调并持有引用，内部异常写 `CONSOLE_LOG`。
  - `NOTIFYICONDATAW`：设 `uCallbackMessage = WM_APP+1`，`szTip` 为运行中/已停止；`Shell_NotifyIconW(NIM_ADD/NIM_MODIFY/NIM_DELETE, ...)`。
  - 菜单：`CreatePopupMenu` + `AppendMenuW` + `TrackPopupMenu(TPM_RETURNCMD|TPM_RIGHTBUTTON)`，左键双击与右键都弹出；WM_COMMAND 分派到 `restart` / `webbrowser.open(dashboard_url(args))` / `stop_child` + `PostQuitMessage`。
  - 消息循环：`GetMessageW` / `TranslateMessage` / `DispatchMessageW`；`WM_TIMER` 每 2 秒检查 `child.poll()`，死亡则 `set_tip("已停止")` 并 `notify` 一次。
  - `RegisterWindowMessageW("TaskbarCreated")` 时重新 `NIM_ADD`，处理资源管理器重启。
  - `acquire_single_instance()`：`kernel32.CreateMutexW(None, True, "yyzj-serve-tray")`；`GetLastError() == ERROR_ALREADY_EXISTS` 返回 False，并保留句柄防 GC。
- [ ] 运行测试确认通过。
- [ ] 手工验证（Windows）：`.pixi\envs\default\pythonw.exe scripts\serve_tray.py` → 无黑窗、图标出现、菜单三项可用、`var/logs/serve-console.log` 有内容。
- [ ] 提交。

### Task 3: 接入 serve.bat 与 deploy 打包

**Files:**
- Modify: `serve.bat`
- Modify: `scripts/package.py`

**Steps:**
- [ ] 修改 `serve.bat`：把 `%PY% scripts\launch.py ...` 一行改成 `%PYW% scripts\serve_tray.py %*`，其中 `PYW=.pixi\envs\default\pythonw.exe`；保留 `PY` 存在性检查（缺失时仍用原报错与 `pause`），并追加 `PYW` 检查。
- [ ] `scripts/package.py:230`：`entries` 元组加入 `"scripts\\serve_tray.py"`。
- [ ] 测试 `test_package_entry_registered`：断言源码中 `entries` 含该字符串。
- [ ] 运行 `python -m pytest tests/test_serve_tray.py -q` 确认通过。
- [ ] 运行 `python -m py_compile scripts/serve_tray.py` 确认语法。
- [ ] 提交。
