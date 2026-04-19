/**
 * PWM Handler Implementation
 */

#include "pwm_hdl.h"
#include "pwm_drv.h"
#include "esp_log.h"

static const char *TAG = "PWM_HDL";

/* Handler state */
static bool g_pwm_handler_initialized = false;

static const char *get_polarity_text(bool output_invert)
{
    return output_invert ? "inverted" : "non-inverted";
}

/**
 * Initialize PWM handler
 */
esp_err_t pwm_hdl_init(void)
{
    if (g_pwm_handler_initialized) {
        ESP_LOGI(TAG, "PWM handler already initialized");
        return ESP_OK;
    }

    esp_err_t ret = pwm_drv_init();
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Failed to initialize PWM driver");
        return ret;
    }

    g_pwm_handler_initialized = true;
    ESP_LOGI(TAG, "PWM handler initialized");

    return ESP_OK;
}

/**
 * Parse and validate PWM command
 */
static esp_err_t parse_pwm_command(const uint8_t *data, uint16_t len, pwm_command_t *cmd)
{
    if (len < PWM_CMD_LEN_LEGACY) {
        ESP_LOGE(TAG, "Invalid command length: %d (expected at least %d)", len, PWM_CMD_LEN_LEGACY);
        return ESP_ERR_INVALID_SIZE;
    }

    /* Parse command */
    cmd->cmd_type = data[0];
    cmd->pin = data[1];
    cmd->frequency = data[2];
    cmd->duty_x10 = (data[4] << 8) | data[3];  /* Little-endian */
    cmd->has_flags = len >= PWM_CMD_LEN_WITH_FLAGS;
    cmd->flags = cmd->has_flags ? data[5] : 0;

    /* Validate */
    if (cmd->cmd_type != PWM_CMD_TYPE) {
        ESP_LOGE(TAG, "Invalid command type: 0x%02X (expected 0x%02X)", cmd->cmd_type, PWM_CMD_TYPE);
        return ESP_ERR_INVALID_ARG;
    }

    if (cmd->pin != 5 && cmd->pin != 6 && cmd->pin != 7) {
        ESP_LOGE(TAG, "Invalid pin: %d (expected 5, 6, or 7)", cmd->pin);
        return ESP_ERR_INVALID_ARG;
    }

    if (cmd->frequency < 80 || cmd->frequency > 120) {
        ESP_LOGE(TAG, "Invalid frequency: %d (range: 80-120)", cmd->frequency);
        return ESP_ERR_INVALID_ARG;
    }

    if (cmd->duty_x10 > 1000) {
        ESP_LOGE(TAG, "Invalid duty: %d (range: 0-1000)", cmd->duty_x10);
        return ESP_ERR_INVALID_ARG;
    }

    if (cmd->has_flags && (cmd->flags & ~PWM_CMD_FLAG_OUTPUT_INVERT) != 0) {
        ESP_LOGE(TAG, "Invalid PWM flags: 0x%02X", cmd->flags);
        return ESP_ERR_INVALID_ARG;
    }

    return ESP_OK;
}

/**
 * Process PWM command from BLE
 */
esp_err_t pwm_hdl_process_command(const uint8_t *data, uint16_t len)
{
    if (!g_pwm_handler_initialized) {
        ESP_LOGE(TAG, "PWM handler not initialized");
        return ESP_ERR_INVALID_STATE;
    }

    if (data == NULL || len == 0) {
        ESP_LOGE(TAG, "Invalid data");
        return ESP_ERR_INVALID_ARG;
    }

    pwm_command_t cmd;
    esp_err_t ret = parse_pwm_command(data, len, &cmd);
    if (ret != ESP_OK) {
        return ret;
    }

    /* Convert duty from x10 to percentage */
    float duty_percent = (float)cmd.duty_x10 / 10.0f;
    bool output_invert = false;

    if (cmd.has_flags) {
        output_invert = (cmd.flags & PWM_CMD_FLAG_OUTPUT_INVERT) != 0;
    } else {
        ret = pwm_drv_get_output_invert(cmd.pin, &output_invert);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "Failed to get current polarity");
            return ret;
        }
    }

    /* Execute PWM configuration */
    ret = pwm_drv_config(cmd.pin, cmd.frequency, duty_percent, output_invert);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "Failed to configure PWM");
        return ret;
    }

    ESP_LOGI(TAG, "PWM configured: GPIO%d, freq=%dHz, duty=%.1f%%, polarity=%s",
             cmd.pin, cmd.frequency, duty_percent, get_polarity_text(output_invert));

    return ESP_OK;
}

/**
 * Deinitialize PWM handler
 */
esp_err_t pwm_hdl_deinit(void)
{
    if (!g_pwm_handler_initialized) {
        return ESP_OK;
    }

    esp_err_t ret = pwm_drv_deinit();
    g_pwm_handler_initialized = false;

    ESP_LOGI(TAG, "PWM handler deinitialized");
    return ret;
}
