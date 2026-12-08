@echo off
rem Double-click to open the EIT scan window. Run "Setup (run once)" first on a new computer.
pushd "%~dp0"
title EIT scan (leave this window open; it closes with the scan window)
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" goto nosetup
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken
"%VPY%" app\eit_scan_gui.py
if errorlevel 1 goto failed
exit /b 0

:nosetup
echo.
echo  The kit isn't set up on this computer yet.
echo  Double-click "Setup (run once)" first. It needs the internet, once.
echo.
pause
exit /b 1

:failed
echo.
echo  The scan window stopped with an error (see above). Details may be in data\error_log.txt.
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
