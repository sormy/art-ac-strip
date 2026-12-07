#include "pairing.h"

#include <stddef.h>
#include <stdint.h>

#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>

#include "led.h"

#define WINDOW_SEC CONFIG_APP_PAIRING_WINDOW_SEC
#define WINDOW_US ((uint64_t)WINDOW_SEC * 1000000u)

static const char *TAG = "pairing";

static volatile bool      s_open;
static portMUX_TYPE       s_mux = portMUX_INITIALIZER_UNLOCKED;   // button, timer, and radio tasks race
static esp_timer_handle_t s_timer;
static pairing_observer_t s_observers[PAIRING_MAX_OBSERVERS];
static size_t             s_observer_count;

static void notify(bool open) {
    led_set_pairing(open);
    for (size_t i = 0; i < s_observer_count; i++) s_observers[i](open);
}

static void on_timeout(void *arg) {
    (void)arg;
    pairing_close("timeout");
}

esp_err_t pairing_init(void) {
    s_open = false;
    s_observer_count = 0;
    const esp_timer_create_args_t args = { .callback = on_timeout, .name = "pairing" };
    esp_err_t err = esp_timer_create(&args, &s_timer);
    if (err != ESP_OK) ESP_LOGE(TAG, "timer create err=%d", err);
    return err;
}

void pairing_open(void) {
    portENTER_CRITICAL(&s_mux);
    s_open = true;
    portEXIT_CRITICAL(&s_mux);
    esp_timer_stop(s_timer);
    esp_timer_start_once(s_timer, WINDOW_US);
    notify(true);
    ESP_LOGI(TAG, "window open %ds", WINDOW_SEC);
}

void pairing_close(const char *why) {
    portENTER_CRITICAL(&s_mux);
    bool was_open = s_open;
    s_open = false;
    portEXIT_CRITICAL(&s_mux);
    if (!was_open) return;
    esp_timer_stop(s_timer);
    notify(false);
    ESP_LOGI(TAG, "window closed (%s)", why);
}

bool pairing_is_open(void) { return s_open; }

bool pairing_add_observer(pairing_observer_t cb) {
    if (s_observer_count == PAIRING_MAX_OBSERVERS) return false;
    s_observers[s_observer_count++] = cb;
    return true;
}
