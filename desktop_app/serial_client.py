"""Serial transport helper for ESP32-C3 USB Serial/JTAG control."""

from __future__ import annotations

import threading
from typing import Callable, Optional

import serial
from serial.tools import list_ports
from PyQt6.QtCore import QThread, pyqtSignal


class SerialReaderThread(QThread):
    """Read UTF-8 lines from the active serial port in the background."""

    line_received = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, port: serial.Serial):
        super().__init__()
        self._port = port
        self._running = True

    def stop(self):
        self._running = False

    def run(self):
        while self._running and self._port.is_open:
            try:
                raw = self._port.readline()
            except serial.SerialException as exc:
                if self._running:
                    self.error.emit(str(exc))
                break

            if not raw:
                continue

            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self.line_received.emit(line)


class SerialClient:
    """Thin wrapper around pyserial with background line reading."""

    def __init__(self):
        self.port: Optional[serial.Serial] = None
        self.reader: Optional[SerialReaderThread] = None
        self.on_line_callback: Optional[Callable[[str], None]] = None
        self.on_error_callback: Optional[Callable[[str], None]] = None
        self._port_lock = threading.Lock()

    def list_ports(self) -> list[dict]:
        results = []
        for port_info in list_ports.comports():
            vid_pid = []
            if port_info.vid is not None:
                vid_pid.append(f"VID:{port_info.vid:04X}")
            if port_info.pid is not None:
                vid_pid.append(f"PID:{port_info.pid:04X}")

            results.append(
                {
                    "device": port_info.device,
                    "description": port_info.description or "Unknown",
                    "hwid": port_info.hwid or "",
                    "vid_pid": " ".join(vid_pid),
                }
            )

        results.sort(key=lambda item: (item["device"], item["description"]))
        return results

    def connect(
        self,
        port_name: str,
        *,
        baudrate: int = 115200,
        on_line: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        self.disconnect()

        port = serial.Serial()
        port.port = port_name
        port.baudrate = baudrate
        port.timeout = 0.2
        port.write_timeout = 1.0
        port.dtr = False
        port.rts = False
        port.open()
        self.port = port
        self.port.reset_input_buffer()
        self.port.reset_output_buffer()

        self.on_line_callback = on_line
        self.on_error_callback = on_error

        self.reader = SerialReaderThread(self.port)
        if on_line is not None:
            self.reader.line_received.connect(on_line)
        if on_error is not None:
            self.reader.error.connect(on_error)
        self.reader.start()
        return True

    def disconnect(self):
        with self._port_lock:
            if self.reader is not None:
                self.reader.stop()
                self.reader.wait(1000)
                self.reader.deleteLater()
                self.reader = None

            if self.port is not None:
                try:
                    if self.port.is_open:
                        self.port.close()
                finally:
                    self.port = None

        self.on_line_callback = None
        self.on_error_callback = None

    def write_line(self, line: str):
        with self._port_lock:
            if self.port is None or not self.port.is_open:
                raise RuntimeError("Not connected")
            payload = (line.rstrip("\r\n") + "\n").encode("utf-8")
            self.port.write(payload)
            self.port.flush()

    def write_bytes(self, data: bytes):
        with self._port_lock:
            if self.port is None or not self.port.is_open:
                raise RuntimeError("Not connected")
            self.port.write(data)
            self.port.flush()

    def is_connected(self) -> bool:
        with self._port_lock:
            return self.port is not None and self.port.is_open
