@echo off
setlocal
cd /d "%~dp0"

set "PY_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    set "PY_CMD=py -3"
) else (
    where python >nul 2>&1
    if %errorlevel%==0 (
        set "PY_CMD=python"
    )
)

if "%PY_CMD%"=="" (
    echo [ERROR] Python 3.11+ was not found on your PATH.
    echo         Download it from https://www.python.org/downloads/
    echo         During setup, be sure to check "Add python.exe to PATH".
    echo.
    pause
    exit /b 1
)

echo [INSTALL] Running AlphaVision-Bridge setup via %PY_CMD%...
%PY_CMD% bootstrap.py %*
set "RC=%errorlevel%"

if %RC% neq 0 (
    echo.
    echo [ERROR] AlphaVision-Bridge setup failed with exit code %RC%.
    pause
    exit /b %RC%
)

echo.
echo [DONE] Setup complete! Run "python run.py" to launch AlphaVision-Bridge.
pause
exit /b 0
