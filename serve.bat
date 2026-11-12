@echo off
rem Dashboard + API for all face profiles. Uses the bundled interpreter only. ASCII, no labels/goto.
rem Example: serve.bat --faces-dir D:\yyzj-config\faces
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
rem Run through scripts\launch.py. Python stays in the foreground of THIS console;
rem the launcher's job object kills the whole tree if Ctrl+C is followed by cmd's
rem "Terminate batch job" or the console window is closed. Never use "start /b":
rem it detaches Python and Ctrl+C is not delivered.
"%PY%" scripts\launch.py run.py serve %*
echo.
echo Server stopped.
pause
