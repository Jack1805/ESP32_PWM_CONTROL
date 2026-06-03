# Control Protocol

This project drives PWM and managed GPIO outputs on the ESP32-C3 over BLE or Type-C USB Serial/JTAG.

## Channels

- GPIO5
- GPIO6
- GPIO7

All three outputs share the same LEDC timer, so they share one frequency and keep the same phase base. Duty cycle is configured per pin. Output polarity can be non-inverted or inverted.

## Command Format

### BLE PWM Packets

The firmware accepts two PWM packet formats over BLE:

- Legacy format: 5 bytes
- Extended format: 6 bytes, where the last byte is a flags field

The desktop app now uses the extended format:

```text
Byte 0: 0x20              PWM command marker
Byte 1: pin               5, 6, or 7
Byte 2: frequency         80-120 Hz
Byte 3: duty_x10 low      little-endian
Byte 4: duty_x10 high     little-endian
Byte 5: flags             bit0 = output invert
```

`duty_x10` is duty cycle multiplied by 10, so:

- `0` = `0.0%`
- `500` = `50.0%`
- `1000` = `100.0%`

## Flags

- `0x00` = non-inverted output
- `0x01` = inverted output

## Examples

```text
20 05 64 F4 01 00   GPIO5, 100 Hz, 50.0%, non-inverted
20 06 64 EE 02 00   GPIO6, 100 Hz, 75.0%, non-inverted
20 07 64 FA 00 01   GPIO7, 100 Hz, 25.0%, inverted
```

### BLE GPIO Packets

The firmware also accepts 3-byte GPIO packets over BLE:

```text
Byte 0: 0x30   GPIO command marker
Byte 1: pin    Managed GPIO output pin
Byte 2: level  0 = OFF, 1 = ON
```

Managed GPIO outputs in the current firmware:

- GPIO1
- GPIO3
- GPIO4
- GPIO10

Notes:

- The GPIO set is intentionally limited to four ordinary pins only: GPIO1, GPIO3, GPIO4, and GPIO10.
- GPIO5, GPIO6, and GPIO7 are reserved here for PWM.
- GPIO2, GPIO8, and GPIO9 are avoided because they are strapping pins on ESP32-C3.
- GPIO0 is intentionally skipped in this board profile after unstable output behavior was observed on the target hardware.
- GPIO12-GPIO17 are avoided because they are typically used by flash.
- GPIO18 and GPIO19 are reserved for USB Serial/JTAG.
- GPIO20 and GPIO21 are avoided because they are the default UART console pins in this project.

Examples:

```text
30 03 01   GPIO3 ON
30 04 00   GPIO4 OFF
```

### USB Serial/JTAG Text Commands

For wired control over the ESP32-C3 Type-C port, the firmware accepts ASCII line commands:

```text
PING
PINS
PWM <pin> <freq_hz> <duty_percent> <invert_0_or_1>
GPIO <pin> <on|off|1|0>
GPIO_GET <pin>
```

Examples:

```text
PWM 5 100 50.0 0
GPIO 4 1
GPIO 4 off
GPIO_GET 4
```

### Important Note About ESP32-C3 Native USB

When using the ESP32-C3 built-in `USB Serial/JTAG` port as the same Type-C port for flashing and wired control:

- Do not keep `ESP-IDF Monitor`, PuTTY, Arduino Serial Monitor, or any other serial terminal open on the same COM port.
- If the desktop app reports `USB Handshake Failed` on a `VID:303A PID:1001` port, the chip is often still in ROM download mode rather than running the application firmware.
- In that case, close all serial tools, press `EN/RESET` once or power-cycle the board, wait 2-3 seconds, then connect again from the desktop app.
- If the board repeatedly re-enters ROM download mode on COM open, prefer BLE or an external USB-UART bridge for reliable wired control on that setup.

## Code References

- Firmware GATT dispatch: [gatt_svr.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/gatt_svr.c)
- Firmware PWM handler: [pwm_hdl.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_hdl.c)
- Firmware PWM driver: [pwm_drv.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_drv.c)
- Desktop app sender: [desktop_app/main.py](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app/main.py)
