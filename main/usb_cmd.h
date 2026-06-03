/**
 * USB Serial/JTAG command interface for ESP32-C3
 */

#ifndef USB_CMD_H_
#define USB_CMD_H_

#include <esp_err.h>

#ifdef __cplusplus
extern "C" {
#endif

esp_err_t usb_cmd_init(void);

#ifdef __cplusplus
}
#endif

#endif /* USB_CMD_H_ */
