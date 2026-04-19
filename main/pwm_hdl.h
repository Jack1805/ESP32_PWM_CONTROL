/**
 * PWM Handler for ESP32-C3
 * Handles PWM control via BLE commands
 */

#ifndef PWM_HDL_H_
#define PWM_HDL_H_

#include <stdbool.h>
#include <stdint.h>
#include <esp_err.h>

#ifdef __cplusplus
extern "C" {
#endif

/* PWM BLE command definition */
#define PWM_CMD_TYPE                 0x20
#define PWM_CMD_LEN_LEGACY           5
#define PWM_CMD_LEN_WITH_FLAGS       6
#define PWM_CMD_FLAG_OUTPUT_INVERT   (1U << 0)

/**
 * PWM Command Structure
 * Format:
 * Byte 0: Command type (0x20 = PWM)
 * Byte 1: Pin number (5, 6, or 7)
 * Byte 2: Frequency (Hz, 80-120)
 * Byte 3-4: Duty cycle * 10 (little-endian uint16, 0-1000 = 0-100%)
 * Byte 5: Optional flags
 *         bit0 = 1 => inverted output
 */
typedef struct {
    uint8_t cmd_type;         /* 0x20 */
    uint8_t pin;              /* 5, 6, or 7 */
    uint8_t frequency;        /* 80-120 */
    uint16_t duty_x10;        /* 0-1000 */
    uint8_t flags;            /* Optional flags byte */
    bool has_flags;           /* true if flags byte was supplied */
} pwm_command_t;

/**
 * Initialize PWM handler
 * Should be called after BLE stack is ready
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_hdl_init(void);

/**
 * Process PWM command from BLE
 * Parses and executes PWM commands received via BLE
 *
 * @param data Pointer to command data
 * @param len  Data length (5 bytes legacy, 6 bytes with flags)
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_hdl_process_command(const uint8_t *data, uint16_t len);

/**
 * Deinitialize PWM handler
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_hdl_deinit(void);

#ifdef __cplusplus
}
#endif

#endif /* PWM_HDL_H_ */
