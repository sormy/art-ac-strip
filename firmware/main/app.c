#include <esp_log.h>
#include <esp_system.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <nvs_flash.h>
#include <sdkconfig.h>

#include "api.h"
#include "auth.h"
#include "ble.h"
#include "button.h"
#include "button_sm.h"
#include "config.h"
#include "debug.h"
#include "debug_log.h"
#include "device_id.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "pm.h"
#include "ports.h"
#include "relay.h"

static const char *TAG = "app";

static void nvs_bootstrap(void) {
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);
}

static void on_button_gesture(button_gesture_t gesture) {
    switch (gesture) {
#if PAIRING_ENABLED
    case BTN_SHORT:
#if CONFIG_APP_CANCEL_PAIRING_ON_PRESS
        pairing_close("cancelled");   // a no-op when closed: a short press otherwise does nothing
#endif
        break;
    case BTN_ARMED_PAIRING:
        led_set_armed(LED_ARM_PAIRING);    // live "release now to pair"
        break;
    case BTN_PAIRING:
        led_set_armed(LED_ARM_NONE);       // hold ended; the open window now drives the breathe
        pairing_open();
        break;
#endif
    case BTN_PRESS_START:
        led_set_armed(LED_ARM_NONE);       // new hold clears any stale armed indicator
        break;
    case BTN_ARMED_FACTORY:
        led_set_armed(LED_ARM_FACTORY);    // live "release now to factory-reset"
        break;
    case BTN_FACTORY:
        ESP_LOGW(TAG, "factory reset");
        ESP_ERROR_CHECK_WITHOUT_ABORT(config_factory_reset());   // never silently leave storage intact
        esp_restart();
        break;
    default:
        break;
    }
}

void app_main(void) {
    esp_log_level_set("nvs", ESP_LOG_INFO);   // ESP-IDF nvs_flash; NIMBLE_NVS stays on to watch bond-store churn
    // ledc's duty_config spam is ESP_EARLY_LOGD (skips this runtime filter); it's muted at compile time in
    // main/CMakeLists.txt instead.
#if CONFIG_APP_DEBUG_LOGS
    ESP_ERROR_CHECK(debug_log_init());   // install the capture ring first so the backlog spans the whole boot
#endif
    nvs_bootstrap();
    ESP_ERROR_CHECK(led_init());     // LED HW up early (D9 OD) while BOOT may be held
    ESP_ERROR_CHECK(relay_init());   // all relays driven OFF before any state is resolved

    if (CONFIG_APP_BOOT_DELAY_MS > 0) {
        vTaskDelay(pdMS_TO_TICKS(CONFIG_APP_BOOT_DELAY_MS));
    }
    ESP_LOGI(TAG, "boot");

    ESP_ERROR_CHECK(config_init());
#if CONFIG_APP_BLE_HMAC_AUTH
    ESP_ERROR_CHECK(auth_init());    // load enrolled secrets before BLE comes up
#endif
    ESP_ERROR_CHECK(ports_init());   // resolve power-on policy / last state, then drive relays to it
    ESP_ERROR_CHECK(api_init());     // transports subscribe to its events
    ESP_ERROR_CHECK(pairing_init());
#if CONFIG_APP_DEBUG_HOOKS
    ESP_ERROR_CHECK(debug_init());   // before the transports that observe it
#endif

    ESP_ERROR_CHECK(ota_init());     // confirm a pending image; cache version for the BLE char
    ESP_ERROR_CHECK(device_id_init());
    ESP_ERROR_CHECK(ble_init(device_id_get()));
    if (config_firmware_changed()) ble_announce_gatt_change();   // firmware updated → re-discover GATT

    button_set_gesture_cb(on_button_gesture);
    ESP_ERROR_CHECK(button_init());

    ESP_ERROR_CHECK(pm_init());
}
