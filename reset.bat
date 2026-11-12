@echo off
rem Delete runtime data (var/ or a face workspace). Uses the bundled interpreter only. ASCII, no labels/goto.
rem Example: reset.bat --face alz   (or reset.bat --all)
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
rem Run through scripts\launch.py: the confirmation prompt stays interactive and
rem Ctrl+C also terminates the Python process tree.
"%PY%" scripts\launch.py run.py reset %*
echo.
pause
