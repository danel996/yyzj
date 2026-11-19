"""serve.bat 守护重启参数解析与启动前端口探测。"""
import socket

from scripts.launch import _parse_args
from yyzj.server.__main__ import _port_available


def test_parse_restart_options():
    code, max_restarts, delay, command = _parse_args([
        "--restart-exit-code", "75", "--max-restarts", "3",
        "--restart-delay", "1.5",
        "--", "run.py", "serve", "--port", "8000",
    ])
    assert code == 75
    assert max_restarts == 3
    assert delay == 1.5
    assert command == ["run.py", "serve", "--port", "8000"]


def test_parse_without_options_keeps_old_behavior():
    code, max_restarts, delay, command = _parse_args(["run.py", "trainer"])
    assert code is None
    assert max_restarts == 5
    assert delay == 2.0
    assert command == ["run.py", "trainer"]


def test_port_probe_detects_listener_and_release():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        assert _port_available("127.0.0.1", port) is False
    assert _port_available("127.0.0.1", port) is True
