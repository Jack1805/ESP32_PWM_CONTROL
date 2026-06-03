"""Smoke test for the desktop BLE controller."""

import asyncio
import sys


print("=" * 50)
print("ESP32-C3 BLE Controller - Smoke Test")
print("=" * 50)
print()

print("1. Checking imports...")
try:
    from PyQt6.QtWidgets import QApplication, QMainWindow  # noqa: F401
    print("   [OK] PyQt6")
except ImportError as exc:
    print(f"   [FAIL] PyQt6: {exc}")
    sys.exit(1)

try:
    from bleak import BleakClient, BleakScanner  # noqa: F401
    print("   [OK] Bleak")
except ImportError as exc:
    print(f"   [FAIL] Bleak: {exc}")
    sys.exit(1)

try:
    import serial  # noqa: F401
    print("   [OK] pyserial")
except ImportError as exc:
    print(f"   [FAIL] pyserial: {exc}")
    sys.exit(1)

try:
    from ble_client import BLEClient
    print("   [OK] Local BLE client module")
except ImportError as exc:
    print(f"   [FAIL] Local BLE client module: {exc}")
    sys.exit(1)

try:
    from serial_client import SerialClient
    print("   [OK] Local serial client module")
except ImportError as exc:
    print(f"   [FAIL] Local serial client module: {exc}")
    sys.exit(1)

print()
print("2. Testing BLE scan (5 seconds)...")


async def test_scan():
    from bleak import BleakScanner

    scanner = BleakScanner()
    return await scanner.discover(timeout=5.0)


try:
    devices = asyncio.run(test_scan())
    print(f"   [OK] Found {len(devices)} BLE devices")
    for device in devices[:5]:
        print(f"     - {device.name or 'Unknown'} ({device.address})")
except Exception as exc:
    print(f"   [FAIL] Scan failed: {exc}")

print()
print("3. Testing BLE client object...")
try:
    client = BLEClient()
    print(f"   [OK] BLE client initialized: {type(client).__name__}")
except Exception as exc:
    print(f"   [FAIL] BLE client init failed: {exc}")
    sys.exit(1)

print()
print("4. Testing serial client object...")
try:
    serial_client = SerialClient()
    print(f"   [OK] Serial client initialized: {type(serial_client).__name__}")
except Exception as exc:
    print(f"   [FAIL] Serial client init failed: {exc}")
    sys.exit(1)

print()
print("=" * 50)
print("[OK] Smoke test finished")
print("=" * 50)
print()
print("Next: run 'python main.py' inside desktop_app, or use the root run script.")
