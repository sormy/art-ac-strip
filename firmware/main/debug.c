#include "debug.h"

#include <sdkconfig.h>

#if CONFIG_APP_DEBUG_HOOKS

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>

#include "button.h"
#include "config.h"
#include "led.h"
#include "pairing.h"
#include "timer_util.h"

#define CMD_BUTTON      "button "
#define CMD_REBOOT      "reboot"
#define CMD_FACTORY     "factory"
#define VERB_DELIMITERS " "
#define BUTTON_MAX_MS   60000
#define ACTION_DELAY_MS 500
#define DECIMAL_BASE    10
#define HEAP_LOG_MS     1000   // fine enough to show the run-up to an exhaustion

static const char *TAG = "debug";

static debug_observer_t   s_observers[DEBUG_MAX_OBSERVERS];
static int                s_observer_count;
static esp_timer_handle_t s_action;
static esp_timer_handle_t s_heap_log;
static bool               s_wipe;   // the pending restart wipes first
static bool               s_busy;   // an action is pending: one at a time
static portMUX_TYPE       s_mux = portMUX_INITIALIZER_UNLOCKED;   // s_busy: BLE and HTTP tasks race

static void notify(void) {
    for (int i = 0; i < s_observer_count; i++) s_observers[i]();
}

static void on_led(led_pattern_t pattern) {
    (void)pattern;
    notify();
}

static void on_window(bool open) {
    (void)open;
    notify();
}

bool debug_add_observer(debug_observer_t cb) {
    if (s_observer_count == DEBUG_MAX_OBSERVERS) return false;
    s_observers[s_observer_count++] = cb;
    return true;
}

static bool claim(void) {
    portENTER_CRITICAL(&s_mux);
    bool free = !s_busy;
    s_busy = true;
    portEXIT_CRITICAL(&s_mux);
    return free;
}

static void release_claim(void) {
    portENTER_CRITICAL(&s_mux);
    s_busy = false;
    portEXIT_CRITICAL(&s_mux);
}

// Runs on the esp_timer task: wiping NVS from inside a NimBLE callback (where the bond store lives) wedges it.
static void restart(void *arg) {
    (void)arg;
    if (s_wipe && config_factory_reset() != ESP_OK) ESP_LOGE(TAG, "factory reset failed");
    esp_restart();
}

static void log_heap(void *arg) {
    (void)arg;
    ESP_LOGD(TAG, "heap free=%u min=%u largest=%u", (unsigned)esp_get_free_heap_size(),
             (unsigned)esp_get_minimum_free_heap_size(), (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_DEFAULT));
}

esp_err_t debug_init(void) {
    s_observer_count = 0;
    s_busy = false;
    esp_err_t err = timer_create_named(restart, "debug", &s_action);
    if (err != ESP_OK) return err;
    err = timer_create_named(log_heap, "debug_heap", &s_heap_log);
    if (err == ESP_OK) err = timer_start_periodic_ms(s_heap_log, HEAP_LOG_MS);
    if (err != ESP_OK) return err;
    if (!pairing_add_observer(on_window)) return ESP_ERR_NO_MEM;
    led_set_observer(on_led);
    return ESP_OK;
}

static esp_err_t schedule_restart(bool wipe) {
    if (!claim()) return ESP_ERR_INVALID_STATE;
    s_wipe = wipe;
    esp_err_t err = timer_start_once_ms(s_action, ACTION_DELAY_MS);
    if (err != ESP_OK) release_claim();
    return err;
}

esp_err_t debug_command(const char *cmd) {
    if (strcmp(cmd, CMD_REBOOT) == 0) {
        ESP_LOGI(TAG, "reboot");
        return schedule_restart(false);
    }
    if (strcmp(cmd, CMD_FACTORY) == 0) {
        ESP_LOGI(TAG, "factory reset");
        return schedule_restart(true);
    }
    if (strncmp(cmd, CMD_BUTTON, strlen(CMD_BUTTON)) == 0) {
        char *end;
        unsigned long ms = strtoul(cmd + strlen(CMD_BUTTON), &end, DECIMAL_BASE);
        if (*end == '\0' && ms >= 1 && ms <= BUTTON_MAX_MS) {
            ESP_LOGI(TAG, "button %lums", ms);
            button_inject_hold((uint32_t)ms);
            return ESP_OK;
        }
    }
    ESP_LOGW(TAG, "rejected '%.*s'", (int)strcspn(cmd, VERB_DELIMITERS), cmd);
    return ESP_ERR_INVALID_ARG;
}

#endif
