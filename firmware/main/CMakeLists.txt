idf_component_register(
    SRCS
        "app.c"
        "led.c"
        "device_id.c"
        "relay.c"
        "config.c"
        "ports_sm.c" "ports.c"
        "api.c" "pairing.c" "utf8.c"
        "button_sm.c" "button.c"
        "ota_sm.c" "ota.c"
        "ble_proto.c" "ble.c"
        "auth.c" "bytes.c"
        "debug.c" "debug_log.c"
        "pm.c"
    INCLUDE_DIRS "."
    PRIV_REQUIRES
        esp_driver_gpio esp_driver_ledc
        esp_pm esp_timer esp_hw_support nvs_flash bt
        app_update esp_app_format esp_system mbedtls
)

# ledc logs every LED-breathe PWM step via ESP_EARLY_LOGD; early logs skip the per-tag runtime filter by
# design, so esp_log_level_set("ledc", ...) can't mute them. Lower the component's compile-time ceiling.
idf_component_get_property(ledc_lib esp_driver_ledc COMPONENT_LIB)
target_compile_definitions(${ledc_lib} PRIVATE LOG_LOCAL_LEVEL=ESP_LOG_INFO)
