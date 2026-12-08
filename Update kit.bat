@echo off
rem Double-click to get the latest kit from GitHub. Your scans (data folder) and setup (.venv) are kept.
pushd "%~dp0"
title EIT scan kit: update
set "VPY=.venv\Scripts\python.exe"
if not exist "%VPY%" set "VPY=python"
"%VPY%" -c "import sys" >nul 2>&1
if errorlevel 1 (echo  No Python found. Install Python from python.org, then run "Setup (run once)". & pause & exit /b 1)
rem The updater may replace this file, so everything after it stays on its line.
"%VPY%" app\update_kit.py --pause & exit /b
