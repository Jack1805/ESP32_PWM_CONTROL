# ESP32-C3 BLE PWM Workspace

This workspace is split into two clear parts:

- ESP-IDF firmware at the workspace root
- Desktop BLE controller under `desktop_app/`

## Layout

```text
bleprph/
|-- CMakeLists.txt              # ESP-IDF project root
|-- main/                       # Firmware sources
|-- desktop_app/                # PyQt6 + Bleak desktop controller
|-- docs/                       # Protocol and project notes
|-- build/                      # ESP-IDF build output (generated)
|-- dist/                       # Legacy app build output (generated)
|-- sdkconfig*                  # ESP-IDF configuration files
`-- tutorial/                   # Original tutorial assets
```

## Firmware

The firmware stays at the workspace root, so the normal ESP-IDF flow does not change:

```powershell
idf.py build
idf.py -p COM3 flash
idf.py -p COM3 monitor
```

Key firmware files:

- [main/main.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/main.c)
- [main/gatt_svr.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/gatt_svr.c)
- [main/pwm_hdl.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_hdl.c)
- [main/pwm_drv.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_drv.c)

## Desktop App

The host-side BLE controller now lives under [desktop_app](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app).

Convenience scripts at the workspace root still work:

- `run.bat` or `run.sh`: launch the desktop app
- `build.bat` or `build.sh`: package the desktop app executable

Important app files:

- [desktop_app/main.py](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app/main.py)
- [desktop_app/ble_client.py](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app/ble_client.py)
- [desktop_app/README.md](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app/README.md)

## Notes

- `build/` at the workspace root is the ESP-IDF build directory.
- `dist/` at the workspace root is a legacy desktop build artifact and can be deleted if no longer needed.
- The BLE PWM command format is documented in [docs/pwm-control.md](/C:/01_Sandbox/01_bluetooth/bleprph/docs/pwm-control.md).
