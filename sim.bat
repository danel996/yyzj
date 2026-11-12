@echo off
rem Deprecated compatibility wrapper. Use opcua_mock_server.bat instead.
rem This file will be removed in a future release.
chcp 65001 >nul
cd /d "%~dp0"
echo [DEPRECATED] sim.bat has been renamed to opcua_mock_server.bat
call "%~dp0opcua_mock_server.bat" %*
