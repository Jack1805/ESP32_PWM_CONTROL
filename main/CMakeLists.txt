set(srcs "main.c"
         "gatt_svr.c"
         "pwm_drv.c"
         "pwm_hdl.c")

idf_component_register(SRCS "usb_cmd.c" "gpio_ctl.c" "${srcs}"
                       INCLUDE_DIRS "."
                       REQUIRES "nvs_flash" "bt" "esp_driver_ledc" "esp_driver_gpio" "esp_driver_usb_serial_jtag")
