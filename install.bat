@echo off
setlocal enabledelayedexpansion
title AlphaVision-Bridge // 1-Click Installer

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "PY_DIR=%ROOT%\.runtime\python"
set "PY_EXE=%PY_DIR%\python.exe"
set "PY_ZIP=%ROOT%\.runtime\python-3.11.9-embed-amd64.zip"
set "GET_PIP=%ROOT%\.runtime\get-pip.py"

echo ============================================================
echo   AlphaVision-Bridge // 1-Click Windows Installer
echo ============================================================

if exist "%PY_EXE%" (
    if exist "%ROOT%\studio_config.json" (
        echo [READY] AlphaVision is already installed. Launching Control Deck...
        if exist "%PY_DIR%\pythonw.exe" (
            start "" "%PY_DIR%\pythonw.exe" "%ROOT%\src\run.py"
        ) else (
            start "" "%PY_EXE%" "%ROOT%\src\run.py"
        )
        exit /b 0
    )
)

if not exist "%PY_EXE%" (
    echo [1/4] Downloading embedded Python 3.11.9...
    if not exist "%ROOT%\.runtime" mkdir "%ROOT%\.runtime"
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "$ProgressPreference = 'SilentlyContinue'; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.11.9/python-3.11.9-embed-amd64.zip' -OutFile '%PY_ZIP%'"
    if errorlevel 1 (
        echo [ERROR] Failed to download Python 3.11.9 embeddable zip.
        pause
        exit /b 1
    )

    echo [2/4] Extracting Python runtime and enabling site-packages...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "Expand-Archive -Path '%PY_ZIP%' -DestinationPath '%PY_DIR%' -Force"
    del /q "%PY_ZIP%" >nul 2>&1

    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "$pth = '%PY_DIR%\python311._pth'; $c = Get-Content $pth; $c = $c -replace '#import site','import site'; $c += '..\\..'; $c += '..\\..\\src'; Set-Content -Path $pth -Value $c"

    echo [2/4] Bootstrapping pip...
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
        "$ProgressPreference = 'SilentlyContinue'; Invoke-WebRequest -Uri 'https://bootstrap.pypa.io/get-pip.py' -OutFile '%GET_PIP%'"
    "%PY_EXE%" "%GET_PIP%" --no-warn-script-location
    del /q "%GET_PIP%" >nul 2>&1
) else (
    echo [1/4] Embedded Python runtime already present. Skipping download.
)

echo [3/4] Installing dependencies from requirements.txt...
"%PY_EXE%" -m pip install --upgrade -r "%ROOT%\requirements.txt" --no-warn-script-location
if errorlevel 1 (
    echo [ERROR] Dependency installation failed.
    pause
    exit /b 1
)

echo [4/4] Running bootstrap.py (models, MateEngine patch, shortcut, first-boot)...
"%PY_EXE%" "%ROOT%\src\bootstrap.py"
if errorlevel 1 (
    echo [WARN] Bootstrap exited with an error. Check the output above.
    pause
    exit /b 1
)

exit /b 0
