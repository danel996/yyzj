@echo off
rem Migrate legacy single-face var/ into var/faces/<old face id>/. Uses the bundled interpreter only.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - migrate-faces
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Re-copy the whole project folder, including the .pixi directory.
  pause
  exit /b 1
)
echo Stop serve.bat and trainer.bat before migration.
echo.
"%PY%" scripts\launch.py run.py migrate-faces %*
echo.
pause
