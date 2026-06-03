"""BLE client helpers for the desktop controller."""

from typing import Callable, Optional

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

# UUIDs from ESP32-C3 firmware
SERVICE_UUID = "59462f12-9512-9599-12c8-58b459a2712d"
CHAR_UUID = "33333333-2222-2222-1111-111100000000"
DESC_UUID = "34343434-2323-2323-1212-120101010101"


class BLEClient:
    def __init__(self):
        self.client: Optional[BleakClient] = None
        self.device: Optional[BLEDevice] = None
        self.on_notify_callback: Optional[Callable] = None
        self.active_notify_uuid: Optional[str] = None
        self.last_warning: Optional[str] = None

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
            self.last_warning = None
            self.client = BleakClient(device_address)
            self.device = None
            self.on_notify_callback = on_notify

            await self.client.connect()

            if on_notify:
                try:
                    await self.start_notifications(CHAR_UUID, on_notify)
                except Exception as exc:
                    self.last_warning = (
                        f"Connected, but default notifications on {CHAR_UUID} are unavailable: {exc}"
                    )

            return True
        except Exception as e:
            print(f"Connection failed: {e}")
            self.last_warning = str(e)
            return False

    async def disconnect(self):
        """Disconnect from BLE device"""
        if self.client:
            try:
                await self.stop_notifications()
            except Exception:
                pass
            await self.client.disconnect()
            self.client = None
            self.device = None
            self.active_notify_uuid = None

    def _notify_callback(self, sender, data):
        """Handle notifications from device"""
        if self.on_notify_callback:
            self.on_notify_callback(sender, data)

    @staticmethod
    def _normalize_uuid(char_uuid: Optional[str]) -> Optional[str]:
        if char_uuid is None:
            return None
        normalized = char_uuid.strip().lower()
        return normalized or None

    async def start_notifications(self, char_uuid: str, on_notify: Optional[Callable] = None) -> str:
        """Subscribe to a characteristic and forward notifications to the Qt layer."""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")

        target_uuid = self._normalize_uuid(char_uuid)
        if target_uuid is None:
            raise ValueError("notification characteristic UUID is empty")

        if on_notify is not None:
            self.on_notify_callback = on_notify

        if self.active_notify_uuid == target_uuid:
            return target_uuid

        if self.active_notify_uuid is not None:
            await self.stop_notifications()

        await self.client.start_notify(target_uuid, self._notify_callback)
        self.active_notify_uuid = target_uuid
        return target_uuid

    async def stop_notifications(self, char_uuid: Optional[str] = None):
        """Stop notifications on the active or requested characteristic."""
        if not self.client or not self.client.is_connected:
            return

        target_uuid = self._normalize_uuid(char_uuid) or self.active_notify_uuid
        if target_uuid is None:
            return

        await self.client.stop_notify(target_uuid)
        if self.active_notify_uuid == target_uuid:
            self.active_notify_uuid = None

    async def read_characteristic(self, char_uuid: Optional[str] = None) -> bytes:
        """Read value from characteristic"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        target_uuid = self._normalize_uuid(char_uuid) or CHAR_UUID
        return await self.client.read_gatt_char(target_uuid)

    async def write_characteristic(self, data: bytes, char_uuid: Optional[str] = None) -> None:
        """Write value to characteristic"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        target_uuid = self._normalize_uuid(char_uuid) or CHAR_UUID
        await self.client.write_gatt_char(target_uuid, data)

    async def write_pwm_command(self, pwm_command: bytes) -> None:
        """Write PWM command to characteristic"""
        await self.write_characteristic(pwm_command, CHAR_UUID)

    async def read_descriptor(self) -> bytes:
        """Read value from descriptor"""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")
        return await self.client.read_gatt_descriptor(DESC_UUID)

    async def discover_characteristics(self) -> list[dict]:
        """List connected GATT characteristics with basic capabilities."""
        if not self.client or not self.client.is_connected:
            raise RuntimeError("Not connected")

        services = self.client.services
        if services is None or not getattr(services, "services", None):
            services = await self.client.get_services()

        entries = []
        for service in services.services.values():
            for characteristic in service.characteristics:
                properties = sorted({prop.lower() for prop in characteristic.properties})
                entries.append(
                    {
                        "service_uuid": service.uuid,
                        "service_description": getattr(service, "description", "") or "",
                        "char_uuid": characteristic.uuid,
                        "char_description": getattr(characteristic, "description", "") or "",
                        "properties": properties,
                        "readable": "read" in properties,
                        "writable": "write" in properties or "write-without-response" in properties,
                        "notifiable": "notify" in properties or "indicate" in properties,
                    }
                )

        entries.sort(key=lambda entry: (entry["service_uuid"], entry["char_uuid"]))
        return entries

    def is_connected(self) -> bool:
        """Check if connected"""
        return self.client is not None and self.client.is_connected
