@echo off
chcp 65001 > nul
title XTU Campus Net Auto Reconnect
cd /d "%~dp0"

set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
set PYTHONIOENCODING=utf-8

echo ============================================================
echo   XTU Campus Net Auto Reconnect
echo   Config  : %~dp0config.json
echo   Log     : %~dp0logs\campus_net.log
echo.
echo   Keep this window open. Close it to stop the daemon.
echo ============================================================
echo.

"%PY%" "%~dp0campus_net.py"

echo.
echo Daemon exited. Press any key to close.
pause > nul
