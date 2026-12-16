@echo off
rem Maintainer only: build the distributable license pyd. Needs Cython + MSVC v142.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - build license pyd
set "PY=..\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
if not exist "%~dp0public.pem" (
  echo [ERROR] Missing tools\public.pem. Run license-tool.bat keygen first.
  pause
  exit /b 2
)
"%PY%" "%~dp0build_license_pyd.py" --save
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo Built: %~dp0license*.pyd
  echo Commit this file and tools\public.pem together.
) else (
  echo [ERROR] Build failed. Need Cython 3.x + MSVC v142; override with YYZJ_VCVARS_VER.
)
pause
exit /b %RC%
