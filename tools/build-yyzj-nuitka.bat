@echo off
setlocal EnableDelayedExpansion
rem Build yyzj + recognizers + algorithms as ONE extension module with Nuitka.
rem --nofollow-imports keeps tensorflow/torch/numpy/etc out of the .pyd:
rem they are imported at runtime from .pixi/envs/default.
rem Nuitka auto-detects MSVC; no vcvars call needed.
rem Needs Build Tools for Visual Studio (C++ desktop workload): https://aka.ms/vs/stable/vs_BuildTools.exe
chcp 65001 >nul
cd /d "%~dp0.."
title yyzj - build single pyd with Nuitka
set "ROOT=%CD%"
set "PY=%ROOT%\.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "%ROOT%\tools\build_yYZJ_nuitka.py"
set "RC=!ERRORLEVEL!"
echo.
if "!RC!"=="0" (
  echo Built: %ROOT%\build\nuitka-yyzj\yyzj.cp310-win_amd64.pyd
  echo Contains yyzj + recognizers + algorithms; third-party libs stay in .pixi.
) else (
  echo [ERROR] Nuitka build failed.
)
if not defined YYZJ_NO_PAUSE pause
exit /b !RC!
