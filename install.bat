@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>&1
if %errorlevel%==0 (
    py -3 bootstrap.py %*
) else (
    python bootstrap.py %*
)

if %errorlevel% neq 0 (
    echo [ERROR] AlphaVision-Bridge setup failed with exit code %errorlevel%.
    exit /b %errorlevel%
)
