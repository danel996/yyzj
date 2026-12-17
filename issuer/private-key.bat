@echo off
setlocal EnableDelayedExpansion
rem 开发机源码工具：私钥导入 import <private.pem 路径>；可选清理 clean（零写删除）。
rem 独立授权包只含 yyzj-issuer.exe（私钥已内嵌，无需 import/clean 工作副本），不包含本批处理。
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - private key
set "PY=..\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
if /i "%~1"=="import" (
  if "%~2"=="" (
    echo Usage: private-key.bat import ^<path to private.pem^>
    exit /b 2
  )
  "%PY%" "%~dp0private_key_tool.py" import "%~2"
  set "RC=!ERRORLEVEL!"
) else if /i "%~1"=="clean" (
  "%PY%" "%~dp0private_key_tool.py" clean
  set "RC=!ERRORLEVEL!"
) else (
  echo Usage: private-key.bat import ^<path to private.pem^>
  echo        private-key.bat clean
  set "RC=2"
)
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
