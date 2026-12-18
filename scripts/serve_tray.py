"""Windows 托盘宿主：让 serve.bat 不再弹出黑色控制台。

用 pythonw.exe 启动，本进程只做两件事：显示通知区图标、管理 scripts/launch.py
子进程。serve 的守护（Job Object、退出码 75 自动重启）仍在 launch.py 内，这里不重复。
"""
from __future__ import annotations

import base64
import ctypes
import os
import subprocess
import sys
import tempfile
import uuid
import webbrowser
from ctypes import wintypes
from pathlib import Path

def _project_root() -> Path:
    """源码运行时取脚本上两级；Nuitka exe 运行时取 exe 所在目录。"""
    arg0 = Path(sys.argv[0])
    # Nuitka onefile 下 __file__ 与 sys.executable 都指向临时解压目录；
    # sys.argv[0] 才是真正的 exe 路径。源码运行时 argv[0] 是 .py。
    if "__compiled__" in globals() or arg0.suffix.lower() == ".exe" or getattr(sys, "frozen", False):
        return arg0.resolve().parent
    return Path(__file__).resolve().parent.parent


ROOT = _project_root()
PYTHON = ROOT / ".pixi/envs/default/python.exe"
LAUNCH = ROOT / "scripts/launch.py"
if not LAUNCH.is_file():
    LAUNCH = LAUNCH.with_suffix(".pyc")  # deploy 包里源码已编成 .pyc
CONSOLE_LOG = ROOT / "var/logs/serve-console.log"

MENU_OPEN, MENU_RESTART, MENU_EXIT = 1, 2, 3

WM_APP = 0x8000
WM_TRAY = WM_APP + 1
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_TIMER = 0x0113
WM_DESTROY = 0x0002
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD = 0x2, 0x100
IDI_APPLICATION = 32512
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
# 16x16 32-bit ICO：深蓝底 + 黄色 Y。内嵌避免 onefile exe 额外带数据文件。
ICON_B64 = (
    "AAABAAEAEBAAAAEAIABoBAAAFgAAACgAAAAQAAAAIAAAAAEAIAAAAAAAQAQAAAAAAAAAAAAAAAAAAAAAAAB5Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P8wzvT/eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//MM70/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P8wzvT/eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//MM70/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//MM70/zDO9P8wzvT/MM70/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//MM70/zDO9P8wzvT/MM70/zDO9P8wzvT/eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P8wzvT/MM70/zDO9P8wzvT/MM70/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P8wzvT/MM70/3lOH/95Th//MM70/zDO9P8wzvT/eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P8wzvT/MM70/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/zDO9P95Th//eU4f/3lOH/95Th//MM70/zDO9P8wzvT/eU4f/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/8wzvT/MM70/zDO9P95Th//eU4f/3lOH/95Th//eU4f/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/zDO9P95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//eU4f/3lOH/95Th//AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=="
)
ERROR_ALREADY_EXISTS = 183
ERROR_CLASS_ALREADY_EXISTS = 1410
TIMER_ID = 1
TIP_RUNNING = "yyzj serve - 运行中"
TIP_STOPPED = "yyzj serve - 已停止"


def option_value(args: list[str], name: str) -> str | None:
    """取 --name value 或 --name=value 形式的参数值。"""
    for i, arg in enumerate(args):
        if arg == name and i + 1 < len(args):
            return args[i + 1]
        if arg.startswith(name + "="):
            return arg.split("=", 1)[1]
    return None


def child_command(args: list[str]) -> list[str]:
    """与 serve.bat 原来的调用逐字一致；%* 对应这里的 args。"""
    # deploy 包把 run.py 编成 run.pyc 并删掉源码，托盘 exe 是编译产物，
    # 无法靠 bat 改写，必须在运行时按 ROOT 实际文件挑入口。
    run = "run.py" if (ROOT / "run.py").is_file() else "run.pyc"
    return [
        str(PYTHON), str(LAUNCH),
        "--restart-exit-code", "75", "--max-restarts", "5", "--restart-delay", "2",
        "--", run, "serve", *args,
    ]


def dashboard_url(args: list[str]) -> str:
    port = option_value(args, "--port")
    if not port:
        try:
            from yyzj.config import load_config
            from yyzj.config_store import ConfigStore

            cfg = load_config(store=ConfigStore(option_value(args, "--config-db")))
            port = str(cfg.server.port)
        except Exception as exc:
            try:
                CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)
                with CONSOLE_LOG.open("a", encoding="utf-8") as fh:
                    fh.write(f"[tray] dashboard_url 读取配置失败: {exc!r}\n")
            except OSError:
                pass
            port = "8000"
    return f"http://127.0.0.1:{port}/"


if os.name == "nt":
    WNDPROC = ctypes.WINFUNCTYPE(
        wintypes.LPARAM, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
            ("guidItem", ctypes.c_ubyte * 16),
            ("hBalloonIcon", wintypes.HICON),
        ]

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", wintypes.POINT),
        ]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = wintypes.LPARAM
    user32.LoadIconW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
    user32.LoadIconW.restype = wintypes.HICON
    user32.LoadImageW.argtypes = [
        wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.LoadImageW.restype = wintypes.HICON
    user32.CreatePopupMenu.restype = wintypes.HMENU
    user32.AppendMenuW.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.TrackPopupMenu.argtypes = [
        wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HWND, wintypes.LPVOID]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, wintypes.LPVOID]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = wintypes.LPARAM
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyMenu.argtypes = [wintypes.HMENU]
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, wintypes.LPVOID]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateEventW.argtypes = [
        wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
    kernel32.ResetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL


def _last_error() -> int:
    return ctypes.get_last_error()


_MUTEX_HANDLE = None
_APP = None
_WNDPROC_REF = None


def acquire_single_instance() -> bool:
    """会话内命名互斥；重复启动静默返回 False。句柄必须保活到进程退出。"""
    global _MUTEX_HANDLE
    handle = kernel32.CreateMutexW(None, True, "yyzj-serve-tray")
    if not handle:
        return True  # 创建失败时宁可继续，不让服务起不来
    if _last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def _fatal(message: str) -> None:
    try:
        CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CONSOLE_LOG.open("a", encoding="utf-8") as fh:
            fh.write(message + "\n")
    except OSError:
        pass
    if os.name == "nt":
        ctypes.windll.user32.MessageBoxW(None, message, "yyzj serve", 0x10)


def _load_icon():
    """从内嵌 ICO 加载图标；换系统默认图标兜底。临时文件加载后即可删除。"""
    fd, path = tempfile.mkstemp(suffix=".ico")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(base64.b64decode(ICON_B64))
        icon = user32.LoadImageW(None, path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE)
    except Exception:
        icon = None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    if not icon:
        icon = user32.LoadIconW(
            None, ctypes.cast(ctypes.c_void_p(IDI_APPLICATION), wintypes.LPCWSTR))
    return icon


class TrayApp:
    def __init__(self, args: list[str]):
        self.args = args
        self.child: subprocess.Popen | None = None
        self.log = None
        self.hwnd = None
        self.nid = None
        self.hicon = None
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.notified = False
        # launch.py 监听此事件：点亮后它走正常 finally 结束整棵进程树。
        # 不能用 TerminateProcess 代替——那会跳过 finally，Job 失效时留下 python.exe 孤儿。
        self.stop_event_name = f"Local\\yyzj-tray-stop-{uuid.uuid4().hex}"
        self.stop_event = (
            kernel32.CreateEventW(None, True, False, self.stop_event_name)
            if os.name == "nt" else None
        )

    def _log_line(self, text: str) -> None:
        try:
            CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)
            with CONSOLE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(f"[tray] {text}\n")
        except OSError:
            pass

    def start_child(self) -> None:
        CONSOLE_LOG.parent.mkdir(parents=True, exist_ok=True)
        self.log = CONSOLE_LOG.open("a", encoding="utf-8", buffering=1)
        env = {**os.environ, "YYZJ_NO_CONSOLE_LOG": "1"}
        if self.stop_event:
            kernel32.ResetEvent(self.stop_event)
            env["YYZJ_STOP_EVENT"] = self.stop_event_name
        kwargs = {}
        if os.name == "nt":
            # Nuitka onefile 宿主会让孩子拿到控制台；显式禁止，避免黑窗复现。
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self.child = subprocess.Popen(
            child_command(self.args), cwd=ROOT, stdout=self.log,
            stderr=subprocess.STDOUT, env=env, **kwargs,
        )
        self.notified = False
        self.set_tip(TIP_RUNNING)

    def stop_child(self) -> None:
        child = self.child
        self.child = None
        if child is not None and child.poll() is None:
            if self.stop_event:
                kernel32.SetEvent(self.stop_event)
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.terminate()
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
        if self.log is not None:
            self.log.close()
            self.log = None

    def restart(self) -> None:
        self.stop_child()
        self.start_child()

    def set_tip(self, text: str) -> None:
        if self.nid is None:
            return
        self.nid.szTip = text
        self.nid.uFlags = NIF_TIP
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def notify(self, title: str, text: str) -> None:
        if self.nid is None:
            return
        self.nid.szInfoTitle = title
        self.nid.szInfo = text
        self.nid.dwInfoFlags = 1  # NIIF_INFO
        self.nid.uTimeoutOrVersion = 5000
        self.nid.uFlags = NIF_TIP | NIF_INFO
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))

    def _add_icon(self) -> None:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.hicon
        nid.szTip = TIP_RUNNING if self.child and self.child.poll() is None else TIP_STOPPED
        self.nid = nid
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _dispatch(self, cmd: int) -> None:
        if cmd == MENU_OPEN:
            webbrowser.open(dashboard_url(self.args))
        elif cmd == MENU_RESTART:
            self.restart()
        elif cmd == MENU_EXIT:
            self.stop_child()
            self.cleanup()
            user32.PostQuitMessage(0)

    def show_menu(self, hwnd) -> None:
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, MENU_OPEN, "打开大屏")
        user32.AppendMenuW(menu, MF_STRING, MENU_RESTART, "重启 serve")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, MENU_EXIT, "退出")
        point = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        user32.SetForegroundWindow(hwnd)
        cmd = user32.TrackPopupMenu(
            menu, TPM_RIGHTBUTTON | TPM_RETURNCMD, point.x, point.y, 0, hwnd, None)
        user32.DestroyMenu(menu)
        if cmd:
            self._dispatch(cmd)

    def on_timer(self) -> None:
        if self.child is not None and self.child.poll() is not None:
            self.child = None
            if self.log is not None:
                self.log.close()
                self.log = None
            self.set_tip(TIP_STOPPED)
            if not self.notified:
                self.notify("yyzj serve", "服务已停止，原因见 var\\logs\\serve-console.log")
                self.notified = True

    def cleanup(self) -> None:
        if self.nid is not None:
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            self.nid = None
        if self.hwnd is not None:
            user32.KillTimer(self.hwnd, TIMER_ID)
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None
        self.stop_child()

    def run(self) -> None:
        global _WNDPROC_REF
        wc = WNDCLASSW()
        _WNDPROC_REF = WNDPROC(_wndproc)
        wc.lpfnWndProc = _WNDPROC_REF
        wc.lpszClassName = "YYZJServeTray"
        wc.hInstance = kernel32.GetModuleHandleW(None)
        if not user32.RegisterClassW(ctypes.byref(wc)):
            if ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
                raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = user32.CreateWindowExW(
            0, "YYZJServeTray", "yyzj serve tray", 0, 0, 0, 0, 0,
            ctypes.c_void_p(-3), None, wc.hInstance, None,
        )
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hicon = _load_icon()
        self._add_icon()
        user32.SetTimer(self.hwnd, TIMER_ID, 2000, None)
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self.cleanup()


def _wndproc(hwnd, msg, wparam, lparam):
    app = _APP
    if app is not None:
        try:
            if msg == WM_TRAY and (lparam & 0xFFFF) in (WM_RBUTTONUP, WM_LBUTTONDBLCLK):
                app.show_menu(hwnd)
                return 0
            if msg == app.taskbar_created and app.nid is not None:
                app._add_icon()
                return 0
            if msg == WM_TIMER:
                app.on_timer()
                return 0
            if msg == WM_DESTROY:
                app.cleanup()
                user32.PostQuitMessage(0)
                return 0
        except Exception as exc:
            app._log_line(f"WndProc 异常: {exc!r}")
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def main(argv: list[str] | None = None) -> int:
    global _APP
    args = list(sys.argv[1:] if argv is None else argv)
    if not PYTHON.is_file():
        _fatal(f"[ERROR] 找不到解释器 {PYTHON}；请先在项目根执行 pixi install。")
        return 1
    if not acquire_single_instance():
        return 0
    app = TrayApp(args)
    _APP = app
    try:
        app.start_child()
        app.run()
    except Exception as exc:
        # pythonw 没有 stdout，未捕获异常等于静默失败，必须落盘。
        _fatal(f"[ERROR] 托盘启动器异常: {exc!r}")
        app.cleanup()
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
