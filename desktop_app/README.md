# Desktop BLE Controller

This directory contains the host-side application used to scan, connect, and send PWM commands to the ESP32-C3 firmware over BLE.

## Highlights

- `PWM Studio` now supports per-channel `Add Current` quick presets so frequently used duty values can be recalled with one click.
- `Auto apply after adjustments` waits for `Enter` or focus loss when you type into numeric editors, which avoids pushing half-complete values while editing.
- Layouts are more responsive on smaller displays: button groups wrap and major panels stack vertically when the window gets narrower.
- `Command Console` adds a dedicated tab for raw hex or UTF-8 commands, GATT characteristic browsing, and notification/read tools for the currently connected BLE device, including non-PWM ESP peripherals.
- `GPIO Control` adds latched switch-style ON/OFF control for four managed non-PWM ESP32-C3 pins: `GPIO1`, `GPIO3`, `GPIO4`, and `GPIO10`.
- `USB Serial/JTAG` support lets the desktop app control the ESP32-C3 through the Type-C port, alongside BLE.

## ESP32-C3 USB Note

The current firmware target is `ESP32-C3`.

- The C3 supports `USB Serial/JTAG` over Type-C.
- The C3 does **not** support custom USB HID device mode like `ESP32-S2/S3`.
- Because of this hardware limitation, the desktop app uses `USB Serial/JTAG` for wired control, not HID.

## Files

```text
desktop_app/
|-- main.py
|-- ble_client.py
|-- requirements.txt
|-- requirements-build.txt
|-- app_spec.spec
|-- run.bat / run.sh
|-- build.bat / build.sh
|-- test.py
`-- PACKAGING.md
```

## Run

From this directory:

```powershell
python -m pip install -r requirements.txt
python main.py
```

From the workspace root you can also use:

```powershell
run.bat
```

or

```bash
./run.sh
```

## Build

To build a desktop executable:

```powershell
build.bat
```

or

```bash
./build.sh
```

This produces `desktop_app/dist/`.

On Windows the packaged executable is:

```text
desktop_app/dist/ESP32_C3_PWM_Studio.exe
```

## BLE PWM Command

The desktop app sends the extended PWM command format:

```text
Byte 0: 0x20
Byte 1: GPIO pin number (5, 6, or 7)
Byte 2: Frequency in Hz (80-120)
Byte 3: Duty * 10, little-endian low byte
Byte 4: Duty * 10, little-endian high byte
Byte 5: Flags, where bit0 = output invert
```

Example:

```text
20 05 64 F4 01 01
```

This means GPIO5, 100 Hz, 50.0% duty, inverted output.

The firmware remains backward-compatible with the old 5-byte command and keeps the current polarity if the flags byte is omitted.

## Script Runner

The desktop app now includes a `Script Runner` tab for building PWM timelines and replaying them over BLE.

- Use `Capture Current PWM` or `Add Blank Step` to create steps.
- Each step defines `duration_ms`, one shared `frequency_hz`, and independent duty/polarity values for GPIO5, GPIO6, and GPIO7.
- Scripts can be saved as `.csv` or `.txt` and loaded back later.
- The loader accepts comma, semicolon, or tab-delimited files.
- Invert columns accept `0/1`, `true/false`, or `inv/nor`.

Expected columns:

```text
duration_ms,frequency_hz,duty5,invert5,duty6,invert6,duty7,invert7,note
```

Example:

```text
duration_ms,frequency_hz,duty5,invert5,duty6,invert6,duty7,invert7,note
500,100,25.0,0,50.0,1,75.0,0,Step A
750,120,10.0,inv,40.0,nor,90.0,inv,Step B
```

## Command Console

The app now includes a `Command Console` tab for generic BLE command work:

- Refresh the connected device's GATT map.
- Pick a writable/readable/notifiable characteristic from the discovered table.
- Send payloads as raw hex bytes or UTF-8 text.
- Optionally append `LF` when the target firmware expects line-based commands.

## USB Control

The app also supports wired control over the ESP32-C3 Type-C port:

- Refresh and select a `USB Serial/JTAG` port in the connection drawer.
- Use the same `PWM Studio` and `GPIO Control` tabs after USB connection.
- Use the `USB Serial/JTAG Tools` section in the `Developer` tab for raw text commands such as `PING`, `PINS`, `GPIO 4 1`, or `PWM 5 100 50.0 0`.

If you see `USB Handshake Failed` on a native ESP32-C3 `VID:303A PID:1001` port:

- Close `ESP-IDF Monitor` and any other serial terminal on that COM port.
- Press `EN/RESET` once or power-cycle the board so it leaves ROM download mode and boots the application.
- Wait 2-3 seconds, then reconnect from the desktop app.

If this repeats consistently on your board/driver combination, prefer BLE or an external USB-UART bridge for wired control.
