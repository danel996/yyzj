@echo off
rem Simulated remote database. Uses the bundled interpreter only. ASCII, no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - sim
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
rem Run Python in the foreground of THIS console so Ctrl+C reaches it and stops
rem the simulator. "start /b" would detach it into a new process group instead.
"%PY%" run.py sim %*
echo.
echo Simulator stopped.
pause
