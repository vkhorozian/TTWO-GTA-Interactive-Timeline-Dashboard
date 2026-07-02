@echo off
setlocal EnableExtensions
title TTWO / GTA Timeline Dashboard

cd /d "%~dp0"

echo.
echo  ============================================
echo   TTWO / GTA Interactive Timeline Dashboard
echo  ============================================
echo.
echo  DISCLAIMER: For fun and education only.
echo  This is NOT financial advice.
echo  See DISCLAIMER.md for full terms.
echo.

where python >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python is not installed or not on PATH.
    echo  Install Python 3.12+ from https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

echo  Installing dependencies...
python -m pip install -r requirements.txt -q
if errorlevel 1 (
    echo  ERROR: Failed to install dependencies.
    pause
    exit /b 1
)

echo.
echo  Generating dashboard...
python generate_ttwo_gta_timeline.py
if errorlevel 1 (
    echo  ERROR: Dashboard generation failed.
    pause
    exit /b 1
)

if not exist "TTWO_GTA_Timeline.html" (
    echo  ERROR: TTWO_GTA_Timeline.html was not created.
    pause
    exit /b 1
)

echo.
echo  Opening TTWO_GTA_Timeline.html in your browser...
start "" "%~dp0TTWO_GTA_Timeline.html"

echo.
echo  Done. Press any key to close this window.
pause >nul
