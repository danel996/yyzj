@echo off
rem Environment self-check. Uses the bundled interpreter only. ASCII, no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - check
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
rem Run through scripts\launch.py so Ctrl+C also terminates the Python process tree.
"%PY%" scripts\launch.py run.py check %*
echo.
pause
