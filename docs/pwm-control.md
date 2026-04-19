# PWM Control Protocol

This project drives three PWM outputs on the ESP32-C3 over BLE.

## Channels

- GPIO5
- GPIO6
- GPIO7

All three outputs share the same LEDC timer, so they share one frequency and keep the same phase base. Duty cycle is configured per pin. Output polarity can be non-inverted or inverted.

## Command Format

The firmware accepts two PWM packet formats:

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

## Code References

- Firmware GATT dispatch: [gatt_svr.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/gatt_svr.c)
- Firmware PWM handler: [pwm_hdl.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_hdl.c)
- Firmware PWM driver: [pwm_drv.c](/C:/01_Sandbox/01_bluetooth/bleprph/main/pwm_drv.c)
- Desktop app sender: [desktop_app/main.py](/C:/01_Sandbox/01_bluetooth/bleprph/desktop_app/main.py)
