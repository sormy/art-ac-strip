set(srcs
    "app.c"
    "led.c"
    "device_id.c"
    "relay.c"
    "config.c"
    "ports_sm.c" "ports.c"
    "api.c" "pairing.c" "utf8.c"
    "button_sm.c" "button.c"
    "ota_sm.c" "ota.c"
    "auth.c" "bytes.c"
    "debug.c" "debug_log.c"
    "pm.c")
# Requirements resolve before sdkconfig loads, so they can't follow the transport choice; a disabled
# stack (bt with BT off) compiles to nothing. Only the source list is per-transport.
set(requires
    esp_driver_gpio esp_driver_ledc
    esp_pm esp_timer esp_hw_support nvs_flash
    app_update esp_app_format esp_system mbedtls
    bt esp_wifi esp_netif esp_http_server espressif__mdns espressif__cjson)

if(CONFIG_APP_HAS_BLE)
    list(APPEND srcs "ble_proto.c" "ble.c")
endif()
set(embed)
if(CONFIG_APP_HAS_WIFI)
    list(APPEND srcs "wifi_sm.c" "wifi.c" "captive_dns.c" "rest_json.c" "rest.c" "rest_sse.c" "rest_auth.c")
    list(APPEND embed "setup.html")
endif()

idf_component_register(SRCS ${srcs} INCLUDE_DIRS "." PRIV_REQUIRES ${requires} EMBED_TXTFILES ${embed})

# ledc logs every LED-breathe PWM step via ESP_EARLY_LOGD; early logs skip the per-tag runtime filter by
# design, so esp_log_level_set("ledc", ...) can't mute them. Lower the component's compile-time ceiling.
idf_component_get_property(ledc_lib esp_driver_ledc COMPONENT_LIB)
target_compile_definitions(${ledc_lib} PRIVATE LOG_LOCAL_LEVEL=ESP_LOG_INFO)
