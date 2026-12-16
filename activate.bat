@echo off
rem 现场激活：双击后粘贴序列号，或 activate.bat <序列号>。
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - activate
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  if not defined YYZJ_NO_PAUSE pause
  exit /b 1
)
if "%~1"=="" (
  set /p "SN=请粘贴序列号后回车: "
) else (
  set "SN=%~1"
)
if "%~2"=="" (
  "%PY%" run.py activate "%SN%"
) else (
  "%PY%" run.py activate "%SN%" --license "%~2"
)
set "RC=%ERRORLEVEL%"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b %RC%
