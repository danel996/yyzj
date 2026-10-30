@echo off
rem Import history and train v0001. Uses the bundled interpreter only. ASCII, no labels/goto.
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
rem Foreground run: Ctrl+C reaches Python and stops it, output stays in order.
"%PY%" run.py bootstrap %*
if errorlevel 1 pause
