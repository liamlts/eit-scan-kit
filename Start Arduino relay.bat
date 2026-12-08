@echo off
rem On the computer the Arduino is plugged into, when the scope is on a different computer.
rem It prints an address (like 10.0.0.5:5050): type that into "Arduino on relay" in the scan window.
pushd "%~dp0"
title EIT Arduino relay (leave open while scanning; Ctrl+C to stop)
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" goto nosetup
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken
"%VPY%" app\mux_relay.py %*
echo.
pause
exit /b 0

:nosetup
echo.
echo  The kit isn't set up on this computer yet. Double-click "Setup (run once)" first.
echo.
pause
exit /b 1

:broken
echo.
echo  The .venv folder doesn't work on this computer (copied from another one, or Python was
echo  reinstalled). Double-click "Setup (run once)" again: it rebuilds it.
echo.
pause
exit /b 1
