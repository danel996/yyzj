@echo off
rem Build development source package: excludes .pixi/, web/node_modules/, var/.
rem Output: packages\yyzj-dev-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package dev
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
rem Foreground run: progress lines stay in order and Ctrl+C stops the packaging.
"%PY%" scripts\package.py dev
echo.
pause
