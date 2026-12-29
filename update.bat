@echo off
setlocal EnableExtensions
title D2R Trade Helper - Updater
cd /d "%~dp0"

if not exist "pyproject.toml" (
    echo [ERROR] Please run update.bat from your extracted D2R Trade Helper folder.
    echo.
    pause
    exit /b 1
)

set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\uv\bin;%PATH%"

where uv >nul 2>nul
if errorlevel 1 (
    echo [ERROR] uv was not found. Please run run.bat once first to complete first-time setup.
    echo.
    pause
    exit /b 1
)

echo Checking GitHub for D2R Trade Helper updates...
echo ^(Your local data\ folder, inventory database, and settings are always preserved.^)
echo.
uv run d2r-trade-helper --update
echo.
pause
