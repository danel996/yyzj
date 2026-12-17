@echo off
rem OPC UA mock: replay REAL 40109 data cut by cut (no noise, no random walk, no fake data).
rem Default port: 40109 (opc.tcp://127.0.0.1:40109).
rem Data: datas\40109mock_401-422*.xlsx (cuts 401-422 of the original 40109 table);
rem cuts 1-400 are imported as history data when the face is created.
rem
rem Standalone: the mock does NOT read config\yyzj.db and needs no face. It waits (all points -1,
rem no cuts) until the project sends a start command; opening the demo face dashboard does that
rem automatically (start cut = the face next cut, interval = the face demo cut interval).
rem Later start commands are ignored. After the last cut it keeps the last frame
rem (no new cuts) until Ctrl+C. The serve "重新演示" action writes demo/reset to
rem rewind to waiting without restarting this window.
rem Examples (append args):
rem   opcua_mock_server_40109.bat --start-cut 401           (skip waiting, start at cut 401 of the table)
rem   opcua_mock_server_40109.bat --start-cut 401 --hold-seconds 5
rem   opcua_mock_server_40109.bat --print-all               (print every support, not just the first 6)
rem Regenerate the two data files: python scripts\split_40109.py
rem The face recognizer must be 40109-20261108 (per-cut snapshot).
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - OPC UA mock 40109
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%"
"%PY%" -c "import sys;sys.argv[0]='mock40109';from yyzj.ingest.mock_opcua import main;sys.exit(main())" %*
echo.
echo OPC UA mock 40109 stopped.
pause
