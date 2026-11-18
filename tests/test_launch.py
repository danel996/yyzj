"""serve.bat 守护重启参数解析与启动前端口探测。"""
import socket

from scripts.launch import DEFAULT_STABLE_SECONDS, _parse_args, _restarts_after
from yyzj.server.__main__ import _port_available


def test_parse_restart_options():
    code, max_restarts, delay, command, stable = _parse_args([
        "--restart-exit-code", "75", "--max-restarts", "3",
        "--restart-delay", "1.5", "--stable-seconds", "120",
        "--", "run.py", "serve", "--port", "8000",
    ])
    assert code == 75
    assert stable == 120
    assert max_restarts == 3
    assert delay == 1.5
    assert command == ["run.py", "serve", "--port", "8000"]


def test_parse_without_options_keeps_old_behavior():
    code, max_restarts, delay, command, stable = _parse_args(["run.py", "trainer"])
    assert code is None
    assert stable == DEFAULT_STABLE_SECONDS
    assert max_restarts == 5
    assert delay == 2.0
    assert command == ["run.py", "trainer"]


def test_restart_counter_resets_after_stable_run():
    """重启上限只拦启动即退出的风暴：正常运行满稳定时长后计数清零，长期运行不会耗尽次数。"""
    assert _restarts_after(5, 30.0, 600.0) == 5          # 刚起就退：继续累计
    assert _restarts_after(5, 600.0, 600.0) == 0         # 稳定运行过：清零
    assert _restarts_after(3, 10_000.0, 0.0) == 3        # 关闭该机制时保持旧行为


def test_port_probe_detects_listener_and_release():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        assert _port_available("127.0.0.1", port) is False
    assert _port_available("127.0.0.1", port) is True
