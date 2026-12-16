@echo off
setlocal EnableDelayedExpansion
rem 授权管理方侧授权工具：license-tool.bat keygen / license-tool.bat issue ^<机器码^> [输出文件]
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - license tool
set "PY=..\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
if /i "%~1"=="keygen" (
  "%PY%" "%~dp0license_tool.py" keygen
  set "RC=!ERRORLEVEL!"
) else if /i "%~1"=="issue" (
  if "%~2"=="" (
    echo 用法: license-tool.bat issue ^<机器码^> [输出文件]
    exit /b 2
  )
  if "%~3"=="" (
    "%PY%" "%~dp0license_tool.py" issue --machine "%~2" --out "%~dp0serial.txt"
  ) else (
    "%PY%" "%~dp0license_tool.py" issue --machine "%~2" --out "%~3"
  )
  set "RC=!ERRORLEVEL!"
) else (
  echo 用法: license-tool.bat keygen
  echo       license-tool.bat issue ^<机器码^> [输出文件]
  set "RC=2"
)
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
