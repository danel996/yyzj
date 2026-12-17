@echo off
rem Build standalone machine code exe (build\machine-code-exe\yyzj-machine-code.exe) with Nuitka.
rem Needs Build Tools for Visual Studio (C++ desktop workload): https://aka.ms/vs/stable/vs_BuildTools.exe
rem Runs after pixi install (nuitka==4.4.3 is pinned in pixi.toml); output exe is self-contained.
chcp 65001 >nul
cd /d "%~dp0.."
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" tools\build_machine_code_exe.py %*
set "RC=%ERRORLEVEL%"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b %RC%
