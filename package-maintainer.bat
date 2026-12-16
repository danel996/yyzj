@echo off
rem Build maintainer source package for the second maintainer who issues serials.
rem Keeps root tools/ (license_tool.py, public.pem, build scripts, prebuilt pyd),
rem excludes private.pem / serial.txt, .pixi/, web/node_modules/, var/.
rem Private key must be handed over offline, never in this package.
rem Output: packages\yyzj-maintainer-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package maintainer
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
rem Run through scripts\launch.py so Ctrl+C also terminates the Python process tree.
"%PY%" scripts\launch.py scripts\package.py maintainer
echo.
pause
