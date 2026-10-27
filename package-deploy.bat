@echo off
rem Build field deployment package: excludes web/node_modules/ and var/, keeps .pixi/.
rem Output: packages\yyzj-deploy-YYYYMMDD-HHMMSS.zip
rem ASCII only; no labels/goto.
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - package deploy
setlocal
set "STAGE=%TEMP%\yyzj-package-deploy-%RANDOM%%RANDOM%"
set "OUTDIR=%~dp0packages"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set "TS=%%i"
if not exist "%OUTDIR%" mkdir "%OUTDIR%"
set "OUT=%OUTDIR%\yyzj-deploy-%TS%.zip"
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%"
echo Staging deployment files...
echo   exclude: web\node_modules\  var\
echo   include: .pixi\ (bundled runtime)
robocopy "%~dp0." "%STAGE%" /E /R:1 /W:1 /XJ /NFL /NDL /NJH /NJS /NP /XD "%~dp0var" "%~dp0web\node_modules" "%~dp0.venv" "%~dp0packages" "%~dp0.pytest_cache" "%~dp0.reasonix" "%~dp0.git"
if errorlevel 8 (
  echo [ERROR] robocopy failed. Check free disk space and file locks.
  rmdir /s /q "%STAGE%"
  pause
  exit /b 1
)
echo Compressing... this includes .pixi\ and may take several minutes.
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
