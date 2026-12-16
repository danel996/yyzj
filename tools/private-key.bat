@echo off
setlocal EnableDelayedExpansion
rem Issuer side: temporarily import the private key from offline media, then clean it after issuing.
rem Usage: private-key.bat import <path to private.pem on offline media> | clean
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
  echo       private-key.bat clean
  set "RC=2"
)
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
