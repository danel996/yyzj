r"""Run a command in a Windows Job Object so Ctrl+C / closing the console kills the whole tree.

The .bat launchers call:

    .pixi\envs\default\python.exe scripts\launch.py run.py serve %*

Why: cmd.exe's "Terminate batch job (Y/N)?" only stops the batch. If the Python
process is inside a long native call (TensorFlow/torch training) it can survive
and keep running with no console. A Job Object with KILL_ON_JOB_CLOSE makes the
OS terminate the whole tree when this launcher exits for any reason: the child
exits normally, this launcher is terminated by cmd, or the console window closes.

This file only uses the standard library, so it also works with a system Python.
On non-Windows platforms it just forwards to the command.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POLL_SECONDS = 0.2
GRACE_SECONDS = 5.0          # let serve/uvicorn shut down cleanly before killing it
KILL_EXIT_CODE = 130

if os.name == "nt":
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
    PROCESS_TERMINATE = 0x0001
    PROCESS_SET_QUOTA = 0x0100
    SYNCHRONIZE = 0x00100000
    WAIT_OBJECT_0 = 0

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        ]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
    ]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateJobObject.restype = wintypes.BOOL
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]
    kernel32.SetConsoleCtrlHandler.restype = wintypes.BOOL
    kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = wintypes.HANDLE


def _enable_ctrl_c() -> None:
    """Clear the 'ignore Ctrl+C' flag inherited from CREATE_NEW_PROCESS_GROUP.

    `start` and some terminals create the console process group with Ctrl+C
    disabled. run.py clears this for itself; the launcher must do the same or it
    would not notice Ctrl+C and could not kill the job.
    """
    if os.name == "nt":
        kernel32.SetConsoleCtrlHandler(None, False)


def _create_job():
    if os.name != "nt":
        return None
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
    )
    if not ok:
        kernel32.CloseHandle(job)
        return None
    return job


def _assign(job, pid: int) -> bool:
    handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.AssignProcessToJobObject(job, handle))
    finally:
        kernel32.CloseHandle(handle)


def _open_parent():
    """Handle used to notice that cmd.exe exited before us (Ctrl+C + Y)."""
    if os.name != "nt":
        return None
    try:
        parent_pid = os.getppid()
    except (AttributeError, OSError):
        return None
    if not parent_pid:
        return None
    return kernel32.OpenProcess(SYNCHRONIZE, False, parent_pid)


def _parent_gone(handle) -> bool:
    return bool(handle) and kernel32.WaitForSingleObject(handle, 0) == WAIT_OBJECT_0


# 托盘宿主退出/重启前点亮此事件，让本进程走正常 finally 结束子进程。
# 直接 TerminateProcess 不执行 finally；Job 创建/分配失败时那样会留下 python.exe 孤儿。
_STOP_EVENT = None


def _open_stop_event():
    name = os.environ.get("YYZJ_STOP_EVENT")
    if os.name != "nt" or not name:
        return None
    return kernel32.OpenEventW(SYNCHRONIZE, False, name)


def _stop_requested() -> bool:
    return bool(_STOP_EVENT) and kernel32.WaitForSingleObject(_STOP_EVENT, 0) == WAIT_OBJECT_0


def _terminate(job, child) -> None:
    if job:
        kernel32.TerminateJobObject(job, KILL_EXIT_CODE)
    else:
        child.terminate()


def _wait_windows(child, job, parent) -> int:
    interrupted = False
    kill_at = 0.0
    while True:
        rc = child.poll()
        if rc is not None:
            return rc
        if _stop_requested():
            _terminate(job, child)
            return child.wait()
        if _parent_gone(parent):
            _terminate(job, child)
            return child.wait()
        if interrupted and time.time() >= kill_at:
            _terminate(job, child)
            return child.wait()
        try:
            time.sleep(POLL_SECONDS)
        except KeyboardInterrupt:
            # Ctrl+C reaches the child too; give uvicorn/trainer a short grace
            # period, then kill whatever is still alive in the job.
            if not interrupted:
                interrupted = True
                kill_at = time.time() + GRACE_SECONDS


# 子进程的守护参数：退出码匹配时重新拉起，最多 max_restarts 次。


def _parse_args(argv: list[str]) -> tuple[int | None, int, float, list[str]]:
    """解析可选的守护参数；`--` 之后是真正要运行的命令。"""
    if "--" in argv:
        i = argv.index("--")
        opts, command = argv[:i], argv[i + 1:]
    else:
        opts, command = [], argv
    restart_code: int | None = None
    max_restarts = 5
    delay = 2.0
    i = 0
    while i < len(opts):
        opt = opts[i]
        if opt == "--restart-exit-code" and i + 1 < len(opts):
            restart_code = int(opts[i + 1])
            i += 2
        elif opt == "--max-restarts" and i + 1 < len(opts):
            max_restarts = max(0, int(opts[i + 1]))
            i += 2
        elif opt == "--restart-delay" and i + 1 < len(opts):
            delay = max(0.0, float(opts[i + 1]))
            i += 2
        else:
            raise SystemExit(f"未知参数：{opt}")
    return restart_code, max_restarts, delay, command


def main(argv: list[str] | None = None) -> int:
    global _STOP_EVENT
    restart_code, max_restarts, delay, args = _parse_args(
        list(sys.argv[1:] if argv is None else argv))
    if not args:
        print("用法：python scripts/launch.py [守护参数 --] <命令> [参数...]", file=sys.stderr)
        return 2
    if restart_code is not None:
        # 让 serve 进程知道自己在守护下，/system/restart 才允许优雅自退。
        os.environ["YYZJ_SUPERVISED"] = "1"

    if os.name != "nt":
        restarts = 0
        while True:
            rc = subprocess.call([sys.executable, *args], cwd=ROOT)
            if restart_code is None or rc != restart_code or restarts >= max_restarts:
                return rc
            restarts += 1
            try:
                time.sleep(delay)
            except KeyboardInterrupt:
                return 130

    _enable_ctrl_c()
    _STOP_EVENT = _open_stop_event()
    job = _create_job()
    parent = _open_parent()
    child = subprocess.Popen([sys.executable, *args], cwd=ROOT)
    if job and not _assign(job, child.pid):
        # Job restrictions can prevent nesting on very old Windows; the normal
        # Ctrl+C path still works, so keep running instead of failing hard.
        kernel32.CloseHandle(job)
        job = None
    restarts = 0
    try:
        while True:
            rc = _wait_windows(child, job, parent)
            if restart_code is None or rc != restart_code or restarts >= max_restarts:
                return rc
            if _parent_gone(parent):
                return rc
            restarts += 1
            print(f"[launch] child exited {rc}; restarting ({restarts}/{max_restarts})...",
                  flush=True)
            try:
                time.sleep(delay)
            except KeyboardInterrupt:
                return 130
            child = subprocess.Popen([sys.executable, *args], cwd=ROOT)
            if job and not _assign(job, child.pid):
                kernel32.CloseHandle(job)
                job = None
    finally:
        if job:
            # KILL_ON_JOB_CLOSE also catches anything the command left behind.
            kernel32.CloseHandle(job)
        # Job 对象创建/分配失败时（例如父进程已在别的 Job 里），仍要主动结束
        # 当前子进程，避免启动失败后 python.exe 继续占用端口。
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if parent:
            kernel32.CloseHandle(parent)
        if _STOP_EVENT:
            kernel32.CloseHandle(_STOP_EVENT)
            _STOP_EVENT = None


if __name__ == "__main__":
    sys.exit(main())
