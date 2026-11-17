@echo off
rem Build field deployment package: keeps root .pixi/ only, excludes nested .pixi/, web/node_modules/, var/.
rem Output: packages\yyzj-deploy-YYYYMMDD-HHMMSS.zip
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
