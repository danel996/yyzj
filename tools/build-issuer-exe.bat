@echo off
rem Build standalone issuer exe (build\issuer-exe\yyzj-issuer.exe) with Nuitka.
rem Needs pip install nuitka==4.4.3 on the build machine; output exe is self-contained.
chcp 65001 >nul
cd /d "%~dp0.."
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" tools\build_issuer_exe.py %*
set "RC=%ERRORLEVEL%"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b %RC%
