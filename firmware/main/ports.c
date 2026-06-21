#include "ports.h"

#include <esp_check.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <sdkconfig.h>

#include "config.h"
#include "ports_sm.h"
#include "relay.h"

#define COMMIT_TASK_NAME   "ports_commit"
#define COMMIT_TASK_STACK  2560
#define COMMIT_TASK_PRIO   2
#define COMMIT_PERIOD_MS   CONFIG_APP_PORTS_COMMIT_DEBOUNCE_MS

static const char *TAG = "ports";

static ports_sm_t        s_sm;
static SemaphoreHandle_t s_mux;
static ports_event_cb_t  s_cb;

static void emit(uint8_t mask) {
    if (s_cb) s_cb(mask);
}

// Caller holds s_mux. Drives relays to the new SM mask; rolls back + flags HARDWARE on failure.
static bool apply_relay_locked(uint8_t before, ports_sm_err_t *err) {
    uint8_t now = ports_sm_mask(&s_sm);
    if (now == before) return false;
    if (relay_set_mask(now) != ESP_OK) {
        ports_sm_set_mask(&s_sm, before);
        *err = PORTS_SM_ERR_HARDWARE;
        ESP_LOGE(TAG, "relay write failed; rolled back to 0x%02x", before);
        return false;
    }
    return true;
}

static ports_sm_err_t mutate(ports_sm_err_t sm_err, uint8_t before) {
    ports_sm_err_t err = sm_err;
    bool changed = (err == PORTS_SM_OK) && apply_relay_locked(before, &err);
    uint8_t mask = ports_sm_mask(&s_sm);
    xSemaphoreGive(s_mux);
    if (changed) emit(mask);
    return err;
}

ports_sm_err_t ports_set_port(uint8_t port, bool on) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t before = ports_sm_mask(&s_sm);
    return mutate(ports_sm_set_port(&s_sm, port, on), before);
}

ports_sm_err_t ports_toggle(uint8_t port) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t before = ports_sm_mask(&s_sm);
    return mutate(ports_sm_toggle(&s_sm, port), before);
}

ports_sm_err_t ports_set_mask(uint8_t mask) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t before = ports_sm_mask(&s_sm);
    return mutate(ports_sm_set_mask(&s_sm, mask), before);
}

ports_sm_err_t ports_all_on(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t before = ports_sm_mask(&s_sm);
    ports_sm_all_on(&s_sm);
    return mutate(PORTS_SM_OK, before);
}

ports_sm_err_t ports_all_off(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t before = ports_sm_mask(&s_sm);
    ports_sm_all_off(&s_sm);
    return mutate(PORTS_SM_OK, before);
}

uint8_t ports_get_state(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t mask = ports_sm_mask(&s_sm);
    xSemaphoreGive(s_mux);
    return mask;
}

void ports_get_defaults(port_default_t out[PORTS_COUNT]) {
    config_get_defaults(out);
}

esp_err_t ports_set_defaults(const port_default_t in[PORTS_COUNT]) {
    return config_set_defaults(in);
}

port_default_t ports_get_system_default(void) {
    return config_get_system_default();
}

esp_err_t ports_set_system_default(port_default_t policy) {
    return config_set_system_default(policy);
}

static void commit_if_dirty(void) {
    port_default_t behavior[PORTS_COUNT];
    config_get_defaults(behavior);
    if (!ports_sm_any_last_state(behavior, config_get_system_default())) return;   // nothing reads it
    xSemaphoreTake(s_mux, portMAX_DELAY);
    uint8_t live = ports_sm_mask(&s_sm);
    xSemaphoreGive(s_mux);
    if (live != config_get_last_state()) {
        esp_err_t e = config_set_last_state(live);
        if (e != ESP_OK) ESP_LOGW(TAG, "persist last_state failed: %s", esp_err_to_name(e));
        else             ESP_LOGD(TAG, "persisted last_state=0x%02x", live);
    }
}

static void commit_task(void *arg) {
    (void)arg;
    while (true) {
        commit_if_dirty();
        vTaskDelay(pdMS_TO_TICKS(COMMIT_PERIOD_MS));
    }
}

esp_err_t ports_init(void) {
    ports_sm_reset(&s_sm);

    port_default_t behavior[PORTS_COUNT];
    config_get_defaults(behavior);
    uint8_t resolved = ports_sm_resolve_startup(behavior, config_get_last_state(),
                                                config_get_system_default());
    ports_sm_set_mask(&s_sm, resolved);
    ESP_RETURN_ON_ERROR(relay_set_mask(resolved), TAG, "apply startup state");

    s_mux = xSemaphoreCreateMutex();
    if (s_mux == NULL) return ESP_ERR_NO_MEM;
    if (xTaskCreate(commit_task, COMMIT_TASK_NAME, COMMIT_TASK_STACK, NULL,
                    COMMIT_TASK_PRIO, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "init state=0x%02x", resolved);
    return ESP_OK;
}

void ports_set_event_cb(ports_event_cb_t cb) { s_cb = cb; }
