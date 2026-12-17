@echo off
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - build packages
rem One-click build: Nuitka pyd -> verify gate -> machine code exe -> issuer exe -> deploy zip -> issuer zip.
rem Underlying script: scripts\build_packages.py (--reuse-exe skips rebuilding up-to-date exes).
rem Needs .pixi env, Node/npm, Nuitka, MSVC.
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" scripts\build_packages.py %*
set "RC=%ERRORLEVEL%"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b %RC%
