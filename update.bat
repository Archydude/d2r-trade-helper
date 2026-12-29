@echo off
cd /d "%~dp0"
echo Checking GitHub for D2R Trade Helper updates...
uv run d2r-trade-helper --update
echo.
pause
