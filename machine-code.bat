@echo off
rem 现场导出机器码：双击即可，输出的样子是 YYZJ-MC-XXXX-...，发给授权管理方申请序列号。
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - machine code
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
"%PY%" scripts\machine_code.py
echo.
pause
