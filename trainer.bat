@echo off
rem Trainer daemon. Uses the bundled interpreter only. ASCII, no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - trainer
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
rem Run Python in the foreground of THIS console so Ctrl+C reaches it and stops
rem the daemon. "start /b" would detach it into a new process group instead.
"%PY%" run.py trainer %*
echo.
echo Trainer stopped.
pause
