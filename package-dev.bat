@echo off
rem Build development source package: excludes .pixi/, web/node_modules/, var/.
rem Output: packages\yyzj-dev-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package dev
setlocal
set "STAGE=%TEMP%\yyzj-package-dev-%RANDOM%%RANDOM%"
set "OUTDIR=%~dp0packages"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "TS=%%i"
if not exist "%OUTDIR%" mkdir "%OUTDIR%"
set "OUT=%OUTDIR%\yyzj-dev-%TS%.zip"
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%"
echo Staging development files...
echo   exclude: .pixi\  web\node_modules\  var\
robocopy "%~dp0." "%STAGE%" /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /XD "%~dp0.pixi" "%~dp0var" "%~dp0web\node_modules" "%~dp0.venv" "%~dp0packages" "%~dp0.pytest_cache" "%~dp0.reasonix" "%~dp0.git" /XF "*.pyc"
if errorlevel 8 (
  echo [ERROR] robocopy failed. Check free disk space and file locks.
  rmdir /s /q "%STAGE%"
  pause
  exit /b 1
)
echo Compressing...
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { Get-ChildItem -LiteralPath '%STAGE%' -Force | Compress-Archive -DestinationPath '%OUT%' -CompressionLevel Optimal -Force -ErrorAction Stop } catch { Write-Host $_.Exception.Message; exit 1 }"
if errorlevel 1 (
  echo [ERROR] Compress-Archive failed.
  rmdir /s /q "%STAGE%"
  pause
  exit /b 1
)
rmdir /s /q "%STAGE%"
echo.
for %%F in ("%OUT%") do echo Package created: %%~fF (%%~zF bytes)
echo.
pause
endlocal
