@echo off
rem OPC UA mock: generate new pressure data from the bundled 40109 history.
rem Start it first, then configure the face's OPC endpoint as opc.tcp://127.0.0.1:4890
rem (namespace 2, supports 1..172, default NodeId template).
rem The address tree mirrors the site: Alz液压支架/<index>/传感器/<point>.
rem Optional overrides: --port 4891 / --host 0.0.0.0
rem Default: 40109 seed rows, 172 supports, one sample per second, runs until stopped.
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
"%PY%" -m yyzj.ingest.mock_opcua %*
echo.
echo OPC UA mock stopped.
pause
