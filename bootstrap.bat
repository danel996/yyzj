@echo off
rem Import history and train initial models per face. Uses the bundled interpreter only. ASCII, no labels/goto.
rem Example: bootstrap.bat --all
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - bootstrap
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
rem Run in the foreground through scripts\launch.py: Ctrl+C stops the batch and the
rem job object also kills the whole Python process tree, including any native call.
"%PY%" scripts\launch.py run.py bootstrap %*
if errorlevel 1 pause
