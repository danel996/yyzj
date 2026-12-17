@echo off
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - git package
rem Package committed current branch + .git history for collaborators.
rem No remote needed. Requires a clean worktree. Output: packages\git-yyzj-*.zip
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" scripts\git_package.py %*
set "RC=%ERRORLEVEL%"
echo.
if not defined YYZJ_NO_PAUSE pause
exit /b %RC%
