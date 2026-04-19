# Desktop BLE Controller

This directory contains the host-side application used to scan, connect, and send PWM commands to the ESP32-C3 firmware over BLE.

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
