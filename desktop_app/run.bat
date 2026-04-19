@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
pushd "%SCRIPT_DIR%"

echo.
echo ========================================
echo ESP32-C3 BLE Controller
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found.
    echo Please install Python 3.10+ and add it to PATH.
    popd
    pause
    exit /b 1
)

echo Installing dependencies...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo ERROR: Failed to install Python dependencies.
    popd
    pause
    exit /b 1
)

echo Starting BLE Controller...
echo.
python main.py

set "EXIT_CODE=%ERRORLEVEL%"
popd
pause
exit /b %EXIT_CODE%
