@echo off
rem Independent OPC UA mock for face 40180 (default opc.tcp://127.0.0.1:40180).
rem Face 40180 is the calibration acceptance face; data comes from the real 40108 table.
rem Data file: datas\40180mock_801-1025*.xlsx (cuts 801-1025, 221 supports).
rem Cuts 1-800 are the history file under datas\40180 history.
rem
rem Standalone: does NOT read config\yyzj.db and does NOT call serve.
rem Start before serve and pass --start-cut 801 to replay 801-900, then pause with
rem pressure -1 and wait for demo/resume or Enter. After calibration, resume from 901.
rem Cuts 951-1000 write a fixed 2.5 MPa stop segment for 50 cut intervals.
rem Examples:
rem   opcua_mock_server_40180.bat --start-cut 801
rem   opcua_mock_server_40180.bat --start-cut 801 --hold-seconds 5
rem Regenerate the two data files: python scripts\split_40180.py
chcp 65001 >nul
cd /d "%~dp0"
title yyzj - OPC UA mock 40180
set "PY=.pixi\envs\default\python.exe"
if not exist "%PY%" (
  echo [ERROR] Bundled interpreter not found: %PY%
  echo         Run pixi install in this folder to create the Python 3.10 environment.
  pause
  exit /b 1
)
set "PATH=%CD%\.pixi\envs\default;%CD%\.pixi\envs\default\Library\bin;%PATH%"
"%PY%" -c "import sys;sys.argv[0]='mock40180';from yyzj.ingest.mock_opcua_40180 import main;sys.exit(main())" %*
echo.
echo OPC UA mock 40180 stopped.
pause
