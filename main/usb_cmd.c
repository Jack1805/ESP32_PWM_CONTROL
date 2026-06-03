/**
 * USB Serial/JTAG command interface for ESP32-C3
 */

#include "usb_cmd.h"

#include <ctype.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/usb_serial_jtag.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "gpio_ctl.h"
#include "pwm_drv.h"

static const char *TAG = "USB_CMD";

#define USB_CMD_TASK_STACK_SIZE   4096
#define USB_CMD_TASK_PRIORITY     8
#define USB_CMD_RX_BUFFER_SIZE    128
#define USB_CMD_LINE_BUFFER_SIZE  128

static bool g_usb_cmd_initialized = false;

static void usb_cmd_send_response(const char *status, const char *fmt, ...)
{
    char payload[160];
    int offset = snprintf(payload, sizeof(payload), "RESP %s ", status);
    if (offset < 0 || offset >= (int)sizeof(payload)) {
        return;
    }

    va_list args;
    va_start(args, fmt);
    int written = vsnprintf(payload + offset, sizeof(payload) - (size_t)offset, fmt, args);
    va_end(args);
    if (written < 0) {
        return;
    }

    size_t total = strnlen(payload, sizeof(payload));
    if (total + 2 >= sizeof(payload)) {
        total = sizeof(payload) - 3;
    }
    payload[total++] = '\r';
    payload[total++] = '\n';
    payload[total] = '\0';

    usb_serial_jtag_write_bytes(payload, total, pdMS_TO_TICKS(50));
    usb_serial_jtag_wait_tx_done(pdMS_TO_TICKS(50));
}

static bool usb_cmd_equals_ignore_case(const char *left, const char *right)
{
    while (*left != '\0' && *right != '\0') {
        if (tolower((unsigned char)*left) != tolower((unsigned char)*right)) {
            return false;
        }
        left++;
        right++;
    }
    return *left == '\0' && *right == '\0';
}

static bool usb_cmd_parse_u8(const char *text, uint8_t *value)
{
    char *end = NULL;
    long parsed = strtol(text, &end, 10);
    if (end == NULL || *end != '\0' || parsed < 0 || parsed > 255) {
        return false;
    }
    *value = (uint8_t)parsed;
    return true;
}

static bool usb_cmd_parse_u16(const char *text, uint16_t *value)
{
    char *end = NULL;
    long parsed = strtol(text, &end, 10);
    if (end == NULL || *end != '\0' || parsed < 0 || parsed > 65535) {
        return false;
    }
    *value = (uint16_t)parsed;
    return true;
}

static bool usb_cmd_parse_float(const char *text, float *value)
{
    char *end = NULL;
    float parsed = strtof(text, &end);
    if (end == NULL || *end != '\0') {
        return false;
    }
    *value = parsed;
    return true;
}

static bool usb_cmd_parse_bool(const char *text, bool *value)
{
    if (usb_cmd_equals_ignore_case(text, "1") ||
        usb_cmd_equals_ignore_case(text, "on") ||
        usb_cmd_equals_ignore_case(text, "true") ||
        usb_cmd_equals_ignore_case(text, "high")) {
        *value = true;
        return true;
    }

    if (usb_cmd_equals_ignore_case(text, "0") ||
        usb_cmd_equals_ignore_case(text, "off") ||
        usb_cmd_equals_ignore_case(text, "false") ||
        usb_cmd_equals_ignore_case(text, "low")) {
        *value = false;
        return true;
    }

    return false;
}

static void usb_cmd_send_supported_pins(void)
{
    size_t count = 0;
    const uint8_t *pins = gpio_ctl_get_supported_pins(&count);
    char pin_list[96] = {0};
    size_t offset = 0;

    for (size_t i = 0; i < count; i++) {
        int written = snprintf(pin_list + offset, sizeof(pin_list) - offset, "%s%u", i == 0 ? "" : ",", pins[i]);
        if (written < 0 || (size_t)written >= sizeof(pin_list) - offset) {
            break;
        }
        offset += (size_t)written;
    }

    usb_cmd_send_response("OK", "PINS %s", pin_list);
}

static void usb_cmd_handle_pwm(int argc, char **argv)
{
    uint8_t pin = 0;
    uint16_t frequency = 0;
    float duty = 0.0f;
    bool invert = false;

    if (argc != 5) {
        usb_cmd_send_response("ERR", "Usage: PWM <pin> <freq_hz> <duty_percent> <invert_0_or_1>");
        return;
    }
    if (!usb_cmd_parse_u8(argv[1], &pin) ||
        !usb_cmd_parse_u16(argv[2], &frequency) ||
        !usb_cmd_parse_float(argv[3], &duty) ||
        !usb_cmd_parse_bool(argv[4], &invert)) {
        usb_cmd_send_response("ERR", "Invalid PWM arguments");
        return;
    }

    esp_err_t ret = pwm_drv_config(pin, frequency, duty, invert);
    if (ret != ESP_OK) {
        usb_cmd_send_response("ERR", "PWM failed: %s", esp_err_to_name(ret));
        return;
    }

    usb_cmd_send_response("OK", "PWM pin=%u freq=%u duty=%.1f invert=%u", pin, frequency, duty, invert ? 1 : 0);
}

static void usb_cmd_handle_gpio(int argc, char **argv)
{
    uint8_t pin = 0;
    bool level = false;

    if (argc != 3) {
        usb_cmd_send_response("ERR", "Usage: GPIO <pin> <on|off|1|0>");
        return;
    }
    if (!usb_cmd_parse_u8(argv[1], &pin) || !usb_cmd_parse_bool(argv[2], &level)) {
        usb_cmd_send_response("ERR", "Invalid GPIO arguments");
        return;
    }

    esp_err_t ret = gpio_ctl_set_level(pin, level);
    if (ret != ESP_OK) {
        usb_cmd_send_response("ERR", "GPIO failed: %s", esp_err_to_name(ret));
        return;
    }

    usb_cmd_send_response("OK", "GPIO pin=%u level=%u", pin, level ? 1 : 0);
}

static void usb_cmd_handle_gpio_get(int argc, char **argv)
{
    uint8_t pin = 0;
    int level = 0;

    if (argc != 2) {
        usb_cmd_send_response("ERR", "Usage: GPIO_GET <pin>");
        return;
    }
    if (!usb_cmd_parse_u8(argv[1], &pin)) {
        usb_cmd_send_response("ERR", "Invalid GPIO pin");
        return;
    }

    esp_err_t ret = gpio_ctl_get_level(pin, &level);
    if (ret != ESP_OK) {
        usb_cmd_send_response("ERR", "GPIO_GET failed: %s", esp_err_to_name(ret));
        return;
    }

    usb_cmd_send_response("OK", "GPIO pin=%u level=%d", pin, level);
}

static void usb_cmd_dispatch_line(char *line)
{
    char *argv[8] = {0};
    int argc = 0;
    char *cursor = line;

    while (*cursor != '\0' && argc < (int)(sizeof(argv) / sizeof(argv[0]))) {
        while (isspace((unsigned char)*cursor)) {
            cursor++;
        }
        if (*cursor == '\0') {
            break;
        }
        argv[argc++] = cursor;
        while (*cursor != '\0' && !isspace((unsigned char)*cursor)) {
            cursor++;
        }
        if (*cursor == '\0') {
            break;
        }
        *cursor++ = '\0';
    }

    if (argc == 0) {
        return;
    }

    if (usb_cmd_equals_ignore_case(argv[0], "PING")) {
        usb_cmd_send_response("OK", "PONG");
        return;
    }
    if (usb_cmd_equals_ignore_case(argv[0], "PINS")) {
        usb_cmd_send_supported_pins();
        return;
    }
    if (usb_cmd_equals_ignore_case(argv[0], "PWM")) {
        usb_cmd_handle_pwm(argc, argv);
        return;
    }
    if (usb_cmd_equals_ignore_case(argv[0], "GPIO")) {
        usb_cmd_handle_gpio(argc, argv);
        return;
    }
    if (usb_cmd_equals_ignore_case(argv[0], "GPIO_GET")) {
        usb_cmd_handle_gpio_get(argc, argv);
        return;
    }
    if (usb_cmd_equals_ignore_case(argv[0], "HELP")) {
        usb_cmd_send_response("OK", "Commands: PING | PINS | PWM <pin> <freq> <duty> <invert> | GPIO <pin> <on|off> | GPIO_GET <pin>");
        return;
    }

    usb_cmd_send_response("ERR", "Unknown command: %s", argv[0]);
}

static void usb_cmd_task(void *arg)
{
    uint8_t rx_buf[USB_CMD_RX_BUFFER_SIZE];
    char line_buf[USB_CMD_LINE_BUFFER_SIZE];
    size_t line_len = 0;

    usb_cmd_send_response("OK", "READY USB_SERIAL_JTAG");

    while (1) {
        int len = usb_serial_jtag_read_bytes(rx_buf, sizeof(rx_buf), pdMS_TO_TICKS(50));
        if (len <= 0) {
            continue;
        }

        for (int i = 0; i < len; i++) {
            char ch = (char)rx_buf[i];
            if (ch == '\r' || ch == '\n') {
                if (line_len > 0) {
                    line_buf[line_len] = '\0';
                    usb_cmd_dispatch_line(line_buf);
                    line_len = 0;
                }
                continue;
            }

            if (line_len + 1 >= sizeof(line_buf)) {
                line_len = 0;
                usb_cmd_send_response("ERR", "Input line too long");
                continue;
            }

            line_buf[line_len++] = ch;
        }
    }
}

esp_err_t usb_cmd_init(void)
{
    if (g_usb_cmd_initialized) {
        return ESP_OK;
    }

    if (!usb_serial_jtag_is_driver_installed()) {
        usb_serial_jtag_driver_config_t config = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
        esp_err_t ret = usb_serial_jtag_driver_install(&config);
        if (ret != ESP_OK) {
            ESP_LOGE(TAG, "Failed to install USB Serial/JTAG driver: %s", esp_err_to_name(ret));
            return ret;
        }
    }

    BaseType_t created = xTaskCreate(usb_cmd_task, "usb_cmd_task", USB_CMD_TASK_STACK_SIZE, NULL, USB_CMD_TASK_PRIORITY, NULL);
    if (created != pdPASS) {
        ESP_LOGE(TAG, "Failed to create USB command task");
        return ESP_FAIL;
    }

    g_usb_cmd_initialized = true;
    ESP_LOGI(TAG, "USB Serial/JTAG command interface initialized");
    return ESP_OK;
}
