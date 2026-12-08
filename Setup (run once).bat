@echo off
rem One-time setup on a Windows computer: a private Python environment (.venv) with what the scan window needs.
setlocal
pushd "%~dp0"
title EIT scan kit - setup
echo.
echo  EIT scan kit: one-time setup
echo  ============================
echo  This makes a private Python environment in the .venv folder and installs numpy, scipy,
echo  matplotlib, pyvisa, pyserial and the USB driver for the scope into it. It needs the internet, this once.
echo.

rem Python 3.9 or newer: the py launcher first ("python" alone can be the Microsoft Store stub).
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto havepy
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto havepy
goto nopython

:havepy
echo  Python found:
%PY% -c "import sys; print('    ' + sys.version.split()[0] + '  ' + sys.executable)"
%PY% -c "import tkinter" >nul 2>&1
if errorlevel 1 goto notk

if not exist ".venv\Scripts\python.exe" goto makevenv
".venv\Scripts\python.exe" -c "import sys" >nul 2>&1
if not errorlevel 1 goto havevenv
echo.
echo  The .venv folder is from another computer or an old Python: making it again ...
rmdir /s /q .venv

:makevenv
echo.
echo  Making .venv ...
%PY% -m venv .venv
if errorlevel 1 goto venvfail

:havevenv
echo.
echo  Installing packages (a few minutes the first time) ...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul 2>&1
".venv\Scripts\python.exe" -m pip install -r app\requirements.txt
if errorlevel 1 goto pipfail

echo.
echo  Checking this computer ...
echo.
".venv\Scripts\python.exe" app\check_setup.py
echo.
echo  Setup finished. Start the scan window with "Start EIT scan".
echo  The scope talks to this computer through TekVISA, which comes with OpenChoice Desktop
echo  (NI-VISA works too). The "VISA (scope driver)" line above names the one it found.
echo  Close OpenChoice Desktop before you scan.
echo.
pause
exit /b 0

:nopython
echo  Python 3.9 or newer was not found.
echo  Install it from https://www.python.org/downloads/ . In the installer, tick "Add python.exe
echo  to PATH" and keep "tcl/tk and IDLE" ticked. Then double-click this file again.
echo.
pause
exit /b 1

:notk
echo  This Python has no tkinter, which the scan window needs. Reinstall Python from python.org
echo  with "tcl/tk and IDLE" ticked (Modify in Settings, Apps), then double-click this file again.
echo.
pause
exit /b 1

:venvfail
echo  Could not make the .venv folder. Is the kit on a USB stick or a read-only drive? Copy the
echo  EIT_scan_kit folder to the Desktop and try again.
echo.
pause
exit /b 1

:pipfail
echo.
echo  pip could not install the packages (see the messages above). Is the computer on the
echo  internet? On a university network a proxy may be needed. If it mentions a path that is too
echo  long, move the EIT_scan_kit folder to C:\EIT_scan_kit. Then double-click this file again.
echo.
pause
exit /b 1
