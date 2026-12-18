@echo off
rem Dashboard + API. Configuration lives in config\yyzj.db; use the browser UI to manage faces.
rem Example: serve.bat --port 8000   (optional: --config-db D:\yyzj-config\yyzj.db)
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - serve tray
set "PY=.pixi\envs\default\python.exe"
set "PYW=.pixi\envs\default\pythonw.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
if not exist "%PYW%" (
  echo [ERROR] GUI interpreter not found: %PYW%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%" & set "PYTHONPATH=%CD%;%PYTHONPATH%"
rem Tray host runs under pythonw.exe (no console). cmd must use `start` here:
rem a GUI exe launched directly keeps this batch window alive until it exits.
rem The host spawns scripts\launch.py, which keeps the Job Object and exit-code-75
rem restart logic. Serve output goes to var\logs\serve-console.log; use the tray
rem icon to restart or exit.
start "" "%PYW%" scripts\serve_tray.py %*
exit /b 0
