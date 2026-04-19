/**
 * PWM Driver Implementation for ESP32-C3
 * Using LEDC (LED PWM Controller) for hardware PWM generation
 */

#include "pwm_drv.h"
#include "esp_log.h"
#include "driver/ledc.h"

static const char *TAG = "PWM_DRV";

/* PWM state */
typedef struct {
    uint16_t frequency;
    float duty5;
    float duty6;
    float duty7;
    bool invert5;
    bool invert6;
    bool invert7;
    bool initialized;
} pwm_state_t;

static pwm_state_t g_pwm_state = {
    .frequency = 100,
    .duty5 = 50.0,
    .duty6 = 50.0,
    .duty7 = 50.0,
    .invert5 = PWM_DEFAULT_OUTPUT_INVERTED,
    .invert6 = PWM_DEFAULT_OUTPUT_INVERTED,
    .invert7 = PWM_DEFAULT_OUTPUT_INVERTED,
    .initialized = false
};

/**
 * LEDC channel mapping
 * GPIO5 -> Channel 0
 * GPIO6 -> Channel 1
 * GPIO7 -> Channel 2
 */
#define LEDC_TIMER          LEDC_TIMER_0
#define LEDC_MODE           LEDC_LOW_SPEED_MODE
#define LEDC_RESOLUTION     LEDC_TIMER_13_BIT  /* 13-bit resolution (0-8191) */

/**
 * Get LEDC channel from GPIO pin
 */
static int get_ledc_channel(uint8_t pin)
{
    if (pin == PWM_PIN_5) return LEDC_CHANNEL_0;
    if (pin == PWM_PIN_6) return LEDC_CHANNEL_1;
    if (pin == PWM_PIN_7) return LEDC_CHANNEL_2;
    return -1;
}

static float *get_duty_state(uint8_t pin)
{
    if (pin == PWM_PIN_5) return &g_pwm_state.duty5;
    if (pin == PWM_PIN_6) return &g_pwm_state.duty6;
    if (pin == PWM_PIN_7) return &g_pwm_state.duty7;
    return NULL;
}

static bool *get_invert_state(uint8_t pin)
{
    if (pin == PWM_PIN_5) return &g_pwm_state.invert5;
    if (pin == PWM_PIN_6) return &g_pwm_state.invert6;
    if (pin == PWM_PIN_7) return &g_pwm_state.invert7;
    return NULL;
}

static const char *get_polarity_text(bool output_invert)
{
    return output_invert ? "inverted" : "non-inverted";
}

/**
 * Calculate duty value from percentage (0-100%)
 * For 13-bit resolution: 0-8191
 */
static uint32_t duty_percent_to_value(float percent)
{
    uint32_t max_duty = (1 << LEDC_RESOLUTION) - 1;
    return (uint32_t)((percent / 100.0) * max_duty);
}

static esp_err_t apply_ledc_channel_config(uint8_t pin)
{
    int channel = get_ledc_channel(pin);
    float *duty_state = get_duty_state(pin);
    bool *invert_state = get_invert_state(pin);

    if (channel < 0 || duty_state == NULL || invert_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    ledc_channel_config_t channel_conf = {
        .gpio_num = pin,
        .speed_mode = LEDC_MODE,
        .channel = channel,
        .timer_sel = LEDC_TIMER,
        .duty = duty_percent_to_value(*duty_state),
        .hpoint = 0,
        .sleep_mode = LEDC_SLEEP_MODE_NO_ALIVE_NO_PD,
        .flags.output_invert = *invert_state,
    };

    return ledc_channel_config(&channel_conf);
}

/**
 * Initialize PWM driver
 */
esp_err_t pwm_drv_init(void)
{
    if (g_pwm_state.initialized) {
        ESP_LOGI(TAG, "PWM driver already initialized");
        return ESP_OK;
    }

    esp_err_t ret = ESP_OK;

    /* Configure timer */
    ledc_timer_config_t timer_conf = {
        .speed_mode       = LEDC_MODE,
        .timer_num        = LEDC_TIMER,
        .duty_resolution  = LEDC_RESOLUTION,
        .freq_hz          = g_pwm_state.frequency,
        .clk_cfg          = LEDC_AUTO_CLK,
    };

    ret = ledc_timer_config(&timer_conf);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Timer configuration failed: %s", esp_err_to_name(ret));
        return ret;
    }

    /* Configure channels with the current state, including polarity. */
    const uint8_t pwm_pins[] = {PWM_PIN_5, PWM_PIN_6, PWM_PIN_7};
    for (int i = 0; i < 3; i++) {
        ret = apply_ledc_channel_config(pwm_pins[i]);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "Channel %d configuration failed: %s", i, esp_err_to_name(ret));
            return ret;
        }
    }

    g_pwm_state.initialized = true;
    ESP_LOGI(TAG,
             "PWM driver initialized: %dHz, default polarity=%s",
             g_pwm_state.frequency,
             get_polarity_text(PWM_DEFAULT_OUTPUT_INVERTED));

    return ESP_OK;
}

/**
 * Configure PWM channel
 */
esp_err_t pwm_drv_config(uint8_t pin, uint16_t frequency, float duty_cycle, bool output_invert)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (pin != PWM_PIN_5 && pin != PWM_PIN_6 && pin != PWM_PIN_7) {
        ESP_LOGE(TAG, "Invalid pin: %d", pin);
        return ESP_ERR_INVALID_ARG;
    }

    if (frequency < PWM_MIN_FREQ || frequency > PWM_MAX_FREQ) {
        ESP_LOGE(TAG, "Invalid frequency: %d", frequency);
        return ESP_ERR_INVALID_ARG;
    }

    if (duty_cycle < PWM_MIN_DUTY || duty_cycle > PWM_MAX_DUTY) {
        ESP_LOGE(TAG, "Invalid duty cycle: %.1f", duty_cycle);
        return ESP_ERR_INVALID_ARG;
    }

    /* Update frequency if changed */
    if (frequency != g_pwm_state.frequency) {
        g_pwm_state.frequency = frequency;

        ledc_timer_config_t timer_conf = {
            .speed_mode       = LEDC_MODE,
            .timer_num        = LEDC_TIMER,
            .duty_resolution  = LEDC_RESOLUTION,
            .freq_hz          = frequency,
            .clk_cfg          = LEDC_AUTO_CLK,
        };

        esp_err_t ret = ledc_timer_config(&timer_conf);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "Frequency update failed: %s", esp_err_to_name(ret));
            return ret;
        }
        ESP_LOGI(TAG, "Frequency updated to %dHz", frequency);
    }

    float *duty_state = get_duty_state(pin);
    bool *invert_state = get_invert_state(pin);
    if (duty_state == NULL || invert_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    *duty_state = duty_cycle;
    *invert_state = output_invert;

    esp_err_t ret = apply_ledc_channel_config(pin);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Channel reconfiguration failed: %s", esp_err_to_name(ret));
        return ret;
    }

    ESP_LOGI(TAG, "PWM configured: GPIO%d, freq=%dHz, duty=%.1f%%, polarity=%s",
             pin, frequency, duty_cycle, get_polarity_text(output_invert));

    return ESP_OK;
}

/**
 * Update PWM duty cycle
 */
esp_err_t pwm_drv_set_duty(uint8_t pin, float duty_cycle)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (duty_cycle < PWM_MIN_DUTY || duty_cycle > PWM_MAX_DUTY) {
        ESP_LOGE(TAG, "Invalid duty cycle: %.1f", duty_cycle);
        return ESP_ERR_INVALID_ARG;
    }

    int channel = get_ledc_channel(pin);
    if (channel < 0) {
        return ESP_ERR_INVALID_ARG;
    }

    float *duty_state = get_duty_state(pin);
    if (duty_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    *duty_state = duty_cycle;

    uint32_t duty_val = duty_percent_to_value(duty_cycle);
    ledc_set_duty(LEDC_MODE, channel, duty_val);
    ledc_update_duty(LEDC_MODE, channel);

    ESP_LOGD(TAG, "Duty updated: GPIO%d = %.1f%%", pin, duty_cycle);
    return ESP_OK;
}

/**
 * Update PWM frequency
 */
esp_err_t pwm_drv_set_frequency(uint16_t frequency)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (frequency < PWM_MIN_FREQ || frequency > PWM_MAX_FREQ) {
        ESP_LOGE(TAG, "Invalid frequency: %d", frequency);
        return ESP_ERR_INVALID_ARG;
    }

    g_pwm_state.frequency = frequency;

    ledc_timer_config_t timer_conf = {
        .speed_mode       = LEDC_MODE,
        .timer_num        = LEDC_TIMER,
        .duty_resolution  = LEDC_RESOLUTION,
        .freq_hz          = frequency,
        .clk_cfg          = LEDC_AUTO_CLK,
    };

    esp_err_t ret = ledc_timer_config(&timer_conf);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Frequency update failed: %s", esp_err_to_name(ret));
        return ret;
    }

    ESP_LOGI(TAG, "PWM frequency updated: %dHz", frequency);
    return ESP_OK;
}

/**
 * Update PWM output polarity at runtime
 */
esp_err_t pwm_drv_set_output_invert(uint8_t pin, bool output_invert)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (pin != PWM_PIN_5 && pin != PWM_PIN_6 && pin != PWM_PIN_7) {
        ESP_LOGE(TAG, "Invalid pin: %d", pin);
        return ESP_ERR_INVALID_ARG;
    }

    bool *invert_state = get_invert_state(pin);
    if (invert_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    *invert_state = output_invert;

    esp_err_t ret = apply_ledc_channel_config(pin);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Failed to update polarity on GPIO%d: %s", pin, esp_err_to_name(ret));
        return ret;
    }

    ESP_LOGI(TAG, "PWM polarity updated: GPIO%d = %s", pin, get_polarity_text(output_invert));
    return ESP_OK;
}

/**
 * Read current PWM polarity
 */
esp_err_t pwm_drv_get_output_invert(uint8_t pin, bool *output_invert)
{
    if (output_invert == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    bool *invert_state = get_invert_state(pin);
    if (invert_state == NULL) {
        return ESP_ERR_INVALID_ARG;
    }

    *output_invert = *invert_state;
    return ESP_OK;
}

/**
 * Start PWM output
 */
esp_err_t pwm_drv_start(uint8_t pin)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (pin != PWM_PIN_5 && pin != PWM_PIN_6 && pin != PWM_PIN_7) {
        ESP_LOGE(TAG, "Invalid pin: %d", pin);
        return ESP_ERR_INVALID_ARG;
    }

    ESP_LOGI(TAG, "PWM started on GPIO%d", pin);
    return ESP_OK;
}

/**
 * Stop PWM output
 */
esp_err_t pwm_drv_stop(uint8_t pin)
{
    if (!g_pwm_state.initialized) {
        ESP_LOGW(TAG, "PWM driver not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (pin != PWM_PIN_5 && pin != PWM_PIN_6 && pin != PWM_PIN_7) {
        ESP_LOGE(TAG, "Invalid pin: %d", pin);
        return ESP_ERR_INVALID_ARG;
    }

    int channel = get_ledc_channel(pin);
    if (channel >= 0) {
        ledc_stop(LEDC_MODE, channel, 0);
    }

    ESP_LOGI(TAG, "PWM stopped on GPIO%d", pin);
    return ESP_OK;
}

/**
 * Deinitialize PWM driver
 */
esp_err_t pwm_drv_deinit(void)
{
    if (!g_pwm_state.initialized) {
        return ESP_OK;
    }

    pwm_drv_stop(PWM_PIN_5);
    pwm_drv_stop(PWM_PIN_6);
    pwm_drv_stop(PWM_PIN_7);

    g_pwm_state.initialized = false;
    ESP_LOGI(TAG, "PWM driver deinitialized");

    return ESP_OK;
}
