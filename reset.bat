@echo off
rem Delete runtime data (var/). Uses the bundled interpreter only. ASCII, no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - reset
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
echo Close serve.bat and trainer.bat first, otherwise the database file is locked.
echo.
rem Foreground run: the interactive confirmation and its output stay in order.
"%PY%" run.py reset %*
echo.
pause
