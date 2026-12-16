@echo off
rem Build field deployment package: excludes .pixi/ (field runs pixi install), web/node_modules/, var/.
rem Compiles all .py to sourceless .pyc and rewrites bat entry points; keeps prebuilt license .pyd.
rem A serial is required to run business commands.
rem Output: packages\deploy-yyzj-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package deploy
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
rem Run through scripts\launch.py so Ctrl+C also terminates the Python process tree.
"%PY%" scripts\launch.py scripts\package.py deploy
echo.
pause
