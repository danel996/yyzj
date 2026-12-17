@echo off
rem Independent OPC UA mock for face 40086 (default opc.tcp://127.0.0.1:40086).
rem Face 40086 uses the real 40108 table data but a separate identity, so it does
rem not conflict with the on-site 40108 face.
rem Data file: datas\40086mock_1001-1025*.xlsx (cuts 1001-1025 of the 40108 table,
rem 221 supports). Cuts 1-1000 are the history file under datas\40086 history.
rem
rem Standalone: does NOT read config\yyzj.db and does NOT call serve.
rem By default it WAITS for the serve start command (demo/start_cut and
rem demo/hold_seconds), then replays cut 1001..1025, holding each cut for the
rem command interval (10s when serve uses demo_cut_seconds=10), and keeps the
rem last frame (no loop) until Ctrl+C. The serve "重新演示" action writes
rem demo/reset to rewind to waiting without restarting this window.
rem SourceTimestamp is the current wall clock; business time is computed by
rem serve's demo_pace, not by this mock.
rem Use --start-cut to skip waiting for standalone debugging.
rem Examples (append args):
rem   opcua_mock_server_40086.bat
rem   opcua_mock_server_40086.bat --start-cut 1001 --hold-seconds 5
rem   opcua_mock_server_40086.bat --print-all
rem Regenerate the two data files: python scripts\split_40086.py
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - OPC UA mock 40086
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%"
"%PY%" -c "import sys;sys.argv[0]='mock40086';from yyzj.ingest.mock_opcua_40086 import main;sys.exit(main())" %*
echo.
echo OPC UA mock 40086 stopped.
pause
