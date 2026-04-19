#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "========================================"
echo "ESP32-C3 BLE Controller"
echo "========================================"
echo ""

if ! command -v python3 >/dev/null 2>&1; then
    echo "ERROR: python3 not found."
    exit 1
fi

echo "Installing dependencies..."
python3 -m pip install -q -r requirements.txt

echo "Starting BLE Controller..."
python3 main.py
