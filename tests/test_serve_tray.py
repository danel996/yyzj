"""serve.bat 托盘启动器：子进程命令、重启顺序、单实例与打包入口。"""
from __future__ import annotations

from scripts import package, serve_tray as tray


def test_child_command():
    cmd = tray.child_command(["--port", "8001"])
    assert cmd[:2] == [str(tray.PYTHON), str(tray.LAUNCH)]
    assert cmd[2:11] == [
        "--restart-exit-code", "75", "--max-restarts", "5", "--restart-delay", "2",
        "--", "run.py", "serve",
    ]
    assert cmd[11:] == ["--port", "8001"]


def test_child_command_deploy_pyc(monkeypatch, tmp_path):
    monkeypatch.setattr(tray, "ROOT", tmp_path)
    (tmp_path / "run.pyc").touch()
    cmd = tray.child_command([])
    assert cmd[9] == "run.pyc"


def test_option_value():
    assert tray.option_value(["--port", "8001"], "--port") == "8001"
    assert tray.option_value(["--port=8002"], "--port") == "8002"
    assert tray.option_value([], "--port") is None


def test_dashboard_url():
    assert tray.dashboard_url(["--port", "8001"]) == "http://127.0.0.1:8001/"


def test_restart_stops_before_start(monkeypatch):
    app = tray.TrayApp([])
    calls = []
    monkeypatch.setattr(app, "stop_child", lambda: calls.append("stop"))
    monkeypatch.setattr(app, "start_child", lambda: calls.append("start"))
    app.restart()
    assert calls == ["stop", "start"]


def test_no_auto_respawn_on_exit_75(monkeypatch):
    app = tray.TrayApp([])
    started = []
    monkeypatch.setattr(app, "start_child", lambda: started.append(True))

    class FakeChild:
        def poll(self):
            return 75

    app.child = FakeChild()
    app.on_timer()
    assert app.child is None
    assert started == []


def test_single_instance_guard(monkeypatch):
    monkeypatch.setattr(tray.kernel32, "CreateMutexW", lambda *a: 1)
    monkeypatch.setattr(tray, "_last_error", lambda: tray.ERROR_ALREADY_EXISTS)
    monkeypatch.setattr(tray.kernel32, "CloseHandle", lambda h: True)
    assert tray.acquire_single_instance() is False


def test_package_entry_registered():
    text = (tray.ROOT / "scripts/package.py").read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if "entries = (" in line)
    assert "serve_tray.py" in line


def test_project_root_detection(monkeypatch, tmp_path):
    real_exe = tray.sys.executable
    exe = tmp_path / "yyzj-tray.exe"
    monkeypatch.setattr(tray.sys, "argv", [str(exe)])
    monkeypatch.setattr(tray.sys, "executable", str(exe))
    assert tray._project_root() == tmp_path.resolve()

    monkeypatch.setattr(tray.sys, "executable", real_exe)
    monkeypatch.setattr(tray.sys, "argv", ["serve_tray.py"])
    assert tray._project_root() == tray.ROOT


def test_package_installs_tray_exe():
    text = (tray.ROOT / "scripts/package.py").read_text(encoding="utf-8")
    assert "install_tray_exe(stage)" in text


def test_deploy_bat_launches_bundled_exe(tmp_path):
    bat = tmp_path / "serve.bat"
    bat.write_text('start "" "%PYW%" scripts\\serve_tray.py %*\n', encoding="utf-8")
    package.rewrite_bat_entries(tmp_path)
    assert 'start "" "%~dp0yyzj-tray.exe" %*' in bat.read_text(encoding="utf-8")
