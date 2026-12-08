@echo off
rem On the computer the Arduino is plugged into, when the scope is on a different computer.
rem Opens the relay window: it shows an address (like 10.0.0.5:5050) to type into "Arduino on relay"
rem in the scan window. Leave it open while scanning.
pushd "%~dp0"
title EIT Arduino relay (closes with the relay window)
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" goto nosetup
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken
"%VPY%" -c "import tkinter" >nul 2>&1
if errorlevel 1 goto text
"%VPY%" app\relay_gui.py %*
if errorlevel 1 goto failed
exit /b 0

:text
rem This Python was installed without tkinter: the same relay, as text in this window
title EIT Arduino relay (leave open while scanning; Ctrl+C to stop)
"%VPY%" app\mux_relay.py %*
echo.
pause
exit /b 0

:failed
echo.
echo  The relay window stopped with an error (see above). Details may be in data\relay_log.txt.
echo.
pause
exit /b 1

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
