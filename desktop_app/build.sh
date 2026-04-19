#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo "========================================"
echo "  BLE Controller - Build for Linux/Mac"
echo "========================================"
echo ""

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: Python 3 is not installed."
    exit 1
fi

echo "[1/3] Installing build dependencies..."
python3 -m pip install -r requirements-build.txt

echo ""
echo "[2/3] Building executable..."
rm -rf build dist
python3 -m PyInstaller --noconfirm --clean app_spec.spec

echo ""
echo "[3/3] Build complete."
echo ""
echo "Executable: $SCRIPT_DIR/dist/ESP32_C3_PWM_Studio"
