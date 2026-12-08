@echo off
rem Checks this computer, the scope and the Arduino (on this computer) without the scan window.
pushd "%~dp0"
title EIT setup check
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" goto nosetup
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 goto broken
"%VPY%" app\check_setup.py --hardware %*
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
