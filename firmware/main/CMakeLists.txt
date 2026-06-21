idf_component_register(
    SRCS
        "app.c"
        "led.c"
        "device_id.c"
        "relay.c"
        "config.c"
        "ports_sm.c" "ports.c"
        "button_sm.c" "button.c"
        "ota_sm.c" "ota.c"
        "ble_proto.c" "ble.c"
        "auth.c"
        "debug_log.c"
        "pm.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES
        esp_driver_gpio esp_driver_ledc
        esp_pm esp_timer esp_hw_support nvs_flash bt
        app_update esp_app_format esp_system mbedtls
)
