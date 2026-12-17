@echo off
rem Dashboard + API. Configuration lives in config\yyzj.db; use the browser UI to manage faces.
rem Example: serve.bat --port 8000   (optional: --config-db D:\yyzj-config\yyzj.db)
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - serve
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%" & set "PYTHONPATH=%CD%;%PYTHONPATH%"
rem Run through scripts\launch.py. Python stays in the foreground of THIS console;
rem the launcher's job object kills the whole tree if Ctrl+C is followed by cmd's
rem "Terminate batch job" or the console window is closed. Never use "start /b":
rem it detaches Python and Ctrl+C is not delivered.
rem Exit code 75 = profile apply requested a full serve restart; the launcher
rem waits 2s and starts serve again (max 5 consecutive restarts).
"%PY%" scripts\launch.py --restart-exit-code 75 --max-restarts 5 --restart-delay 2 -- run.py serve %*
echo.
echo Server stopped.
pause
