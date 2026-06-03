/**
 * GPIO Output Control for ESP32-C3
 */

#ifndef GPIO_CTL_H_
#define GPIO_CTL_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <esp_err.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GPIO_CMD_TYPE        0x30
#define GPIO_CMD_LEN         3

esp_err_t gpio_ctl_init(void);
esp_err_t gpio_ctl_set_level(uint8_t pin, bool level);
esp_err_t gpio_ctl_get_level(uint8_t pin, int *level);
bool gpio_ctl_is_supported_pin(uint8_t pin);
const uint8_t *gpio_ctl_get_supported_pins(size_t *count);
esp_err_t gpio_ctl_process_command(const uint8_t *data, uint16_t len);

#ifdef __cplusplus
}
#endif

#endif /* GPIO_CTL_H_ */
