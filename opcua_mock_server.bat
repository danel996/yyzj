@echo off
rem OPC UA mock: replay REAL 40109 data cut by cut (no noise, no random walk, no fake data).
rem Data: datas\40109mock_401-422cut.xlsx (cuts 401-422 of the original 40109 table);
rem cuts 1-400 are imported as history data when the face is created.
rem
rem Default: --face auto. The mock finds the demo face in config\yyzj.db (mock data source
rem with a demo cut interval), holds each cut for that interval and starts from the face's
rem next cut number. After the last cut it keeps the last frame (no new cuts) until Ctrl+C.
rem Change the cut interval in the face's OPC dialog, then restart this window.
rem Examples (append args to override):
rem   opcua_mock_server.bat --face face-0010          (pick the demo face explicitly)
rem   opcua_mock_server.bat --start-cut 410           (force the start cut of the original table)
rem   opcua_mock_server.bat --print-all               (print every support, not just the first 6)
rem Standalone debug without the config db:
rem   .pixi\envs\default\python.exe -m yyzj.ingest.mock_opcua --hold-seconds 5 --start-cut 401
rem Regenerate the two data files: python scripts\split_40109.py
rem The face recognizer must be 40109-20261108 (per-cut snapshot).
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - OPC UA mock
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%"
"%PY%" -m yyzj.ingest.mock_opcua --face auto %*
echo.
echo OPC UA mock stopped.
pause
