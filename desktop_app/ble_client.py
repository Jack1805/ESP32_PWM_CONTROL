"""BLE Client for ESP32-C3 Peripheral"""
import asyncio
from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice
from typing import Optional, Callable

# UUIDs from ESP32-C3 firmware
SERVICE_UUID = "59462f12-9512-9599-12c8-58b459a2712d"
CHAR_UUID = "33333333-2222-2222-1111-111100000000"
DESC_UUID = "34343434-2323-2323-1212-120101010101"


class BLEClient:
    def __init__(self):
        self.client: Optional[BleakClient] = None
        self.device: Optional[BLEDevice] = None
        self.on_notify_callback: Optional[Callable] = None

    async def scan_devices(self) -> list[dict]:
        """Scan for BLE devices"""
        devices = await BleakScanner.discover()
        results = []
        for device in devices:
            # Get RSSI from advertisement data
            rssi = device.rssi if hasattr(device, 'rssi') else 'N/A'
            results.append({
                'name': device.name or 'Unknown',
                'address': device.address,
                'rssi': rssi,
                'device': device
            })
        return results

    async def connect(self, device_address: str, on_notify: Optional[Callable] = None) -> bool:
        """Connect to BLE device"""
        try:
            self.client = BleakClient(device_address)
            self.on_notify_callback = on_notify

            await self.client.connect()

            # Subscribe to notifications
            if on_notify:
                await self.client.start_notify(CHAR_UUID, self._notify_callback)

            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            return False

    async def disconnect(self):
        """Disconnect from BLE device"""
        if self.client:
            try:
                await self.client.stop_notify(CHAR_UUID)
            except:
                pass
            await self.client.disconnect()
            self.client = None

    def _notify_callback(self, sender, data):
        """Handle notifications from device"""
        if self.on_notify_callback:
            self.on_notify_callback(sender, data)

    async def read_characteristic(self) -> bytes:
        """Read value from characteristic"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        return await self.client.read_gatt_char(CHAR_UUID)

    async def write_characteristic(self, data: bytes) -> None:
        """Write value to characteristic"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        await self.client.write_gatt_char(CHAR_UUID, data)

    async def write_pwm_command(self, pwm_command: bytes) -> None:
        """Write PWM command to characteristic"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        await self.client.write_gatt_char(CHAR_UUID, pwm_command)

    async def read_descriptor(self) -> bytes:
        """Read value from descriptor"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        return await self.client.read_gatt_descriptor(DESC_UUID)

    def is_connected(self) -> bool:
        """Check if connected"""
        return self.client is not None and self.client.is_connected
