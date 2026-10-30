@echo off
rem Dashboard + API. Uses the bundled interpreter only. ASCII, no labels/goto.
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
rem Run Python in the foreground of THIS console. Never use "start /b" here: it
rem puts Python in a new process group, Ctrl+C is then never delivered to it,
rem this batch returns to the prompt at once and Python keeps drawing over that
rem prompt (garbled overlapping text) until someone kills it by hand.
rem cmd may ask "Terminate batch job (Y/N)?" after Ctrl+C. That prompt belongs to
rem cmd.exe and cannot be suppressed from a .bat file; answer Y. Running
rem ".pixi\envs\default\python.exe run.py serve" directly has no such prompt.
"%PY%" run.py serve %*
echo.
echo Server stopped.
pause
