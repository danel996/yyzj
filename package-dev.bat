@echo off
rem Build development source package: excludes .pixi/ (root and nested), web/node_modules/, var/.
rem Output: packages\yyzj-dev-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package dev
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
rem Run through scripts\launch.py so Ctrl+C also terminates the Python process tree.
"%PY%" scripts\launch.py scripts\package.py dev
echo.
pause
