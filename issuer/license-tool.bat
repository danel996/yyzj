@echo off
setlocal EnableDelayedExpansion
rem 开发机源码工具：keygen 生成密钥；issue --machine 机器码 [--out 输出文件] 生成授权序列号。
rem 独立授权包只含 yyzj-issuer.exe（交互式纯授权），不包含本批处理。
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - license tool
set "PY=..\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
if /i "%~1"=="keygen" (
  "%PY%" "%~dp0license_tool.py" keygen
  set "RC=!ERRORLEVEL!"
) else if /i "%~1"=="issue" (
  if /i not "%~2"=="--machine" (
    echo 用法: license-tool.bat issue --machine ^<机器码^> [--out ^<输出文件^>]
    exit /b 2
  )
  set "MC=%~3"
  if not defined MC (
    echo 用法: license-tool.bat issue --machine ^<机器码^> [--out ^<输出文件^>]
    exit /b 2
  )
  if /i "%~4"=="--out" (
    set "OUT=%~5"
    if not defined OUT (
      echo 用法: license-tool.bat issue --machine ^<机器码^> [--out ^<输出文件^>]
      exit /b 2
    )
  ) else (
    set "OUT=%~dp0serial.txt"
  )
  "%PY%" "%~dp0license_tool.py" issue --machine "!MC!" --out "!OUT!"
  set "RC=!ERRORLEVEL!"
) else (
  echo 用法: license-tool.bat keygen
  echo       license-tool.bat issue --machine ^<机器码^> [--out ^<输出文件^>]
  set "RC=2"
)
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
