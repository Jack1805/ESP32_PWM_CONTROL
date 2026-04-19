@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
pushd "%SCRIPT_DIR%"

echo.
echo ========================================
echo  BLE Controller - Build for Windows
echo ========================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python is not installed or not in PATH.
    echo Please install Python 3.10+ from https://www.python.org/
    popd
    pause
    exit /b 1
)

echo [1/3] Installing build dependencies...
python -m pip install -r requirements-build.txt
if errorlevel 1 (
    echo ERROR: Failed to install dependencies.
    popd
    pause
    exit /b 1
)

echo.
echo [2/3] Building executable...
rmdir /s /q build dist 2>nul
python -m PyInstaller --noconfirm --clean app_spec.spec
if errorlevel 1 (
    echo ERROR: PyInstaller failed.
    popd
    pause
    exit /b 1
)

echo.
echo [3/3] Build complete.
echo.
echo Output: %SCRIPT_DIR%dist\ESP32_C3_PWM_Studio.exe
echo.
popd
pause
