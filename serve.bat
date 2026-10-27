@echo off
rem Dashboard + API. Uses the bundled interpreter only. ASCII, no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - serve
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%"
"%PY%" run.py serve %*
echo.
echo Server stopped.
pause
