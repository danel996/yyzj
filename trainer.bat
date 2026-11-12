@echo off
rem Trainer daemon across face profiles. Uses the bundled interpreter only. ASCII, no labels/goto.
rem Example: trainer.bat --face alz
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
rem Run through scripts\launch.py. Python stays in the foreground of THIS console;
rem the launcher's job object kills the whole tree on Ctrl+C or console close.
"%PY%" scripts\launch.py run.py trainer %*
echo.
echo Trainer stopped.
pause
