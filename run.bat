@echo off
setlocal EnableExtensions
title D2R Trade Helper
cd /d "%~dp0"

echo ============================================================
echo   D2R Trade Helper - Local Offline OCR ^& Trade Dashboard
echo ============================================================
echo.

REM Guard against double-clicking run.bat inside an unextracted ZIP preview
if not exist "pyproject.toml" (
    echo [ERROR] Please extract ^(Unzip^) the entire ZIP archive to a permanent folder first,
    echo         then double-click run.bat inside the extracted folder.
    echo.
    pause
    exit /b 1
)

REM Make sure common uv install locations are visible in PATH in this session
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\uv\bin;%PATH%"

where uv >nul 2>nul
if errorlevel 1 (
    echo [1/2] First-time setup: installing uv ^(fast Python runtime manager^)...
    echo.
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if errorlevel 1 (
        echo.
        echo [ERROR] Could not install uv automatically. Please check your internet connection
        echo         and try again, or install uv manually from https://docs.astral.sh/uv/
        echo.
        pause
        exit /b 1
    )
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%LOCALAPPDATA%\uv\bin;%PATH%"
    where uv >nul 2>nul
    if errorlevel 1 (
        echo.
        echo [INFO] uv was installed! Please close this window and double-click run.bat once more.
        echo.
        pause
        exit /b 0
    )
    echo.
)

if not exist ".venv\Scripts\python.exe" (
    echo [2/2] First-time setup: installing Python 3.13 ^& offline D2R Exocet OCR engine...
    echo       ^(One-time download, usually takes 30-60 seconds^)
    echo.
    if exist "uv.lock" (
        uv sync --frozen
    ) else (
        uv sync
    )
    if errorlevel 1 (
        echo.
        echo [ERROR] Dependency installation failed. Check the error above and try again.
        echo.
        pause
        exit /b 1
    )
    echo.
)

echo Starting D2R Trade Helper...
echo   - Dashboard:     http://127.0.0.1:8765
echo   - Scan cursor:   Ctrl + Alt + S  ^(hover an item in D2R^)
echo   - Scan clipboard: Ctrl + Alt + V ^(after Win + Shift + S^)
echo.
echo Keep this window open while playing ^(you can minimize it^).
echo Close this window anytime to stop D2R Trade Helper.
echo.

uv run d2r-trade-helper %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" (
    echo.
    echo D2R Trade Helper exited with code %EXIT_CODE%.
    pause
)
exit /b %EXIT_CODE%
