@echo off
rem Build field deployment package: keeps .pixi/, excludes web/node_modules/ and var/.
rem Output: packages\yyzj-deploy-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package deploy
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
rem Foreground run: progress lines stay in order and Ctrl+C stops the packaging.
"%PY%" scripts\package.py deploy
echo.
pause
