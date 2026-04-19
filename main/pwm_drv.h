/**
 * PWM Driver for ESP32-C3
 * Controls PWM output on GPIO pins 5, 6, 7
 * Same frequency, phase, different duty cycles
 */

#ifndef PWM_DRV_H_
#define PWM_DRV_H_

#include <stdint.h>
#include <stdbool.h>
#include <esp_err.h>

#ifdef __cplusplus
extern "C" {
#endif

/* PWM Pin Configuration */
#define PWM_PIN_5   5
#define PWM_PIN_6   6
#define PWM_PIN_7   7

/* PWM Constraints */
#define PWM_MIN_FREQ  80    /* Hz */
#define PWM_MAX_FREQ  120   /* Hz */
#define PWM_MIN_DUTY  0.0   /* % */
#define PWM_MAX_DUTY  100.0 /* % */

/* PWM Output Polarity */
#define PWM_OUTPUT_NON_INVERTED  false
#define PWM_OUTPUT_INVERTED      true

/*
 * Default startup polarity for all three PWM outputs.
 * Set to PWM_OUTPUT_INVERTED if the firmware should boot in inverted mode.
 */
#ifndef PWM_DEFAULT_OUTPUT_INVERTED
#define PWM_DEFAULT_OUTPUT_INVERTED PWM_OUTPUT_NON_INVERTED
#endif

/* PWM Channel Configuration */
typedef struct {
    uint8_t pin;           /* GPIO pin number */
    uint16_t frequency;    /* Frequency in Hz */
    float duty_cycle;      /* Duty cycle in % (0.0-100.0) */
    bool output_invert;    /* true = inverted, false = non-inverted */
    bool enabled;          /* Is PWM enabled */
} pwm_channel_t;

/**
 * Initialize PWM driver
 * Sets up LEDC (LED PWM Controller) for ESP32-C3
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_init(void);

/**
 * Configure PWM channel
 *
 * @param pin GPIO pin number (5, 6, or 7)
 * @param frequency Frequency in Hz (80-120)
 * @param duty_cycle Duty cycle in % (0.0-100.0)
 * @param output_invert true = inverted, false = non-inverted
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_config(uint8_t pin, uint16_t frequency, float duty_cycle, bool output_invert);

/**
 * Update PWM duty cycle
 *
 * @param pin GPIO pin number (5, 6, or 7)
 * @param duty_cycle New duty cycle in % (0.0-100.0)
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_set_duty(uint8_t pin, float duty_cycle);

/**
 * Update PWM frequency (affects all channels)
 *
 * @param frequency New frequency in Hz (80-120)
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_set_frequency(uint16_t frequency);

/**
 * Update PWM output polarity for a channel at runtime
 *
 * @param pin GPIO pin number (5, 6, or 7)
 * @param output_invert true = inverted, false = non-inverted
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_set_output_invert(uint8_t pin, bool output_invert);

/**
 * Read current PWM output polarity for a channel
 *
 * @param pin GPIO pin number (5, 6, or 7)
 * @param output_invert Output pointer for current polarity
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_get_output_invert(uint8_t pin, bool *output_invert);

/**
 * Start PWM output
 *
 * @param pin GPIO pin number (5, 6, or 7)
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_start(uint8_t pin);

/**
 * Stop PWM output
 *
 * @param pin GPIO pin number (5, 6, or 7)
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_stop(uint8_t pin);

/**
 * Deinitialize PWM driver
 *
 * @return ESP_OK on success
 */
esp_err_t pwm_drv_deinit(void);

#ifdef __cplusplus
}
#endif

#endif /* PWM_DRV_H_ */
