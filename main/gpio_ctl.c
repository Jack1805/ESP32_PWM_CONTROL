/**
 * GPIO Output Control Implementation for ESP32-C3
 */

#include "gpio_ctl.h"

#include <inttypes.h>

#include "driver/gpio.h"
#include "esp_log.h"

static const char *TAG = "GPIO_CTL";

/*
 * Managed GPIO outputs:
 * - Limited to four standard GPIOs
 * - Excludes GPIO0 after board-level instability was observed on the target
 * - Excludes PWM pins GPIO5/6/7
 * - Excludes strapping pins GPIO2/8/9
 * - Excludes flash pins GPIO12-17
 * - Excludes USB Serial/JTAG pins GPIO18/19
 * - Excludes default UART pins GPIO20/21
 */
static const uint8_t GPIO_CTL_SUPPORTED_PINS[] = {
    1, 3, 4, 10,
};

static bool g_gpio_initialized = false;

static esp_err_t gpio_ctl_apply_level(uint8_t pin, bool level)
{
    gpio_num_t gpio_num = (gpio_num_t)pin;
    esp_err_t ret = gpio_hold_dis(gpio_num);
    if (ret != ESP_OK && ret != ESP_ERR_NOT_SUPPORTED) {
        ESP_LOGE(TAG, "Failed to release hold on GPIO%" PRIu8 ": %s", pin, esp_err_to_name(ret));
        return ret;
    }

    ret = gpio_set_level(gpio_num, level ? 1 : 0);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Failed to set GPIO%" PRIu8 ": %s", pin, esp_err_to_name(ret));
        return ret;
    }

    ret = gpio_hold_en(gpio_num);
    if (ret != ESP_OK && ret != ESP_ERR_NOT_SUPPORTED) {
        ESP_LOGE(TAG, "Failed to hold GPIO%" PRIu8 ": %s", pin, esp_err_to_name(ret));
        return ret;
    }

    return ESP_OK;
}

static bool gpio_ctl_parse_level(uint8_t raw_level, bool *level)
{
    if (raw_level == 0U) {
        *level = false;
        return true;
    }
    if (raw_level == 1U) {
        *level = true;
        return true;
    }
    return false;
}

bool gpio_ctl_is_supported_pin(uint8_t pin)
{
    for (size_t i = 0; i < sizeof(GPIO_CTL_SUPPORTED_PINS); i++) {
        if (GPIO_CTL_SUPPORTED_PINS[i] == pin) {
            return true;
        }
    }
    return false;
}

const uint8_t *gpio_ctl_get_supported_pins(size_t *count)
{
    if (count != NULL) {
        *count = sizeof(GPIO_CTL_SUPPORTED_PINS);
    }
    return GPIO_CTL_SUPPORTED_PINS;
}

esp_err_t gpio_ctl_init(void)
{
    if (g_gpio_initialized) {
        return ESP_OK;
    }

    gpio_config_t io_conf = {
        .intr_type = GPIO_INTR_DISABLE,
        .mode = GPIO_MODE_OUTPUT,
        .pin_bit_mask = 0,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .pull_up_en = GPIO_PULLUP_DISABLE,
    };

    for (size_t i = 0; i < sizeof(GPIO_CTL_SUPPORTED_PINS); i++) {
        io_conf.pin_bit_mask |= (1ULL << GPIO_CTL_SUPPORTED_PINS[i]);
    }

    esp_err_t ret = gpio_config(&io_conf);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Failed to configure GPIO outputs: %s", esp_err_to_name(ret));
        return ret;
    }

    for (size_t i = 0; i < sizeof(GPIO_CTL_SUPPORTED_PINS); i++) {
        ret = gpio_ctl_apply_level(GPIO_CTL_SUPPORTED_PINS[i], false);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "Failed to clear GPIO%" PRIu8 ": %s", GPIO_CTL_SUPPORTED_PINS[i], esp_err_to_name(ret));
            return ret;
        }
    }

    g_gpio_initialized = true;
    ESP_LOGI(TAG, "GPIO control initialized for %u managed outputs", (unsigned)sizeof(GPIO_CTL_SUPPORTED_PINS));
    return ESP_OK;
}

esp_err_t gpio_ctl_set_level(uint8_t pin, bool level)
{
    if (!g_gpio_initialized) {
        return ESP_ERR_INVALID_STATE;
    }
    if (!gpio_ctl_is_supported_pin(pin)) {
        ESP_LOGE(TAG, "Unsupported GPIO%" PRIu8, pin);
        return ESP_ERR_INVALID_ARG;
    }

    esp_err_t ret = gpio_ctl_apply_level(pin, level);
    if (ret == ESP_OK) {
        ESP_LOGI(TAG, "GPIO%" PRIu8 " -> %s", pin, level ? "ON" : "OFF");
    }
    return ret;
}

esp_err_t gpio_ctl_get_level(uint8_t pin, int *level)
{
    if (!g_gpio_initialized) {
        return ESP_ERR_INVALID_STATE;
    }
    if (level == NULL || !gpio_ctl_is_supported_pin(pin)) {
        return ESP_ERR_INVALID_ARG;
    }

    *level = gpio_get_level(pin);
    return ESP_OK;
}

esp_err_t gpio_ctl_process_command(const uint8_t *data, uint16_t len)
{
    if (!g_gpio_initialized) {
        ESP_LOGE(TAG, "GPIO control not initialized");
        return ESP_ERR_INVALID_STATE;
    }
    if (data == NULL || len != GPIO_CMD_LEN) {
        ESP_LOGE(TAG, "Invalid GPIO command length: %u", len);
        return ESP_ERR_INVALID_SIZE;
    }
    if (data[0] != GPIO_CMD_TYPE) {
        ESP_LOGE(TAG, "Invalid GPIO command type: 0x%02X", data[0]);
        return ESP_ERR_INVALID_ARG;
    }

    bool level = false;
    if (!gpio_ctl_parse_level(data[2], &level)) {
        ESP_LOGE(TAG, "Invalid GPIO level byte: %u", data[2]);
        return ESP_ERR_INVALID_ARG;
    }

    return gpio_ctl_set_level(data[1], level);
}
