@echo off
setlocal EnableDelayedExpansion
rem 开发机源码工具：直接双击生成 RSA 密钥对 issuer\private.pem / issuer\public.pem（覆盖旧文件）。
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - keygen
set "PY=..\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0license_tool.py" keygen
set "RC=!ERRORLEVEL!"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
