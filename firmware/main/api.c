#include "api.h"

#include <stddef.h>
#include <string.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include "config.h"
#include "ports.h"
#include "utf8.h"

static const char *TAG = "api";

static api_subscriber_t s_subscribers[API_MAX_SUBSCRIBERS];
static size_t           s_subscriber_count;
static SemaphoreHandle_t s_rename;   // keeps NVS and RAM agreeing when renames race

static void publish(const api_event_t *event) {
    for (size_t i = 0; i < s_subscriber_count; i++) s_subscribers[i](event);
}

static void on_ports_event(port_mask_t mask) {
    publish(&(api_event_t){ .kind = API_EVENT_PORTS, .ports = mask });
}

static api_err_t from_ports(ports_sm_err_t err) {
    switch (err) {
    case PORTS_SM_OK:           return API_OK;
    case PORTS_SM_ERR_HARDWARE: return API_ERR_HARDWARE;
    default:                    return API_ERR_BAD_ARG;
    }
}

esp_err_t api_init(void) {
    s_subscriber_count = 0;
    if (!s_rename) s_rename = xSemaphoreCreateMutex();
    if (!s_rename) return ESP_ERR_NO_MEM;
    ports_set_event_cb(on_ports_event);
    return ESP_OK;
}

bool api_subscribe(api_subscriber_t cb) {
    if (s_subscriber_count == API_MAX_SUBSCRIBERS) return false;
    s_subscribers[s_subscriber_count++] = cb;
    return true;
}

port_mask_t api_ports_get(void) { return ports_get_state(); }

api_err_t api_port_set(uint8_t port, bool on) { return from_ports(ports_set_port(port, on)); }

api_err_t api_port_toggle(uint8_t port) { return from_ports(ports_toggle(port)); }

api_err_t api_ports_apply(port_mask_t mask) { return from_ports(ports_set_mask(mask)); }

api_err_t api_ports_all(bool on) { return from_ports(on ? ports_all_on() : ports_all_off()); }

void api_name_get(char out[API_NAME_MAX + 1]) { config_get_name(out); }

api_err_t api_name_set(const char *name, size_t len) {
    if (len > API_NAME_MAX || !utf8_is_printable((const uint8_t *)name, len)) return API_ERR_BAD_ARG;
    char z[API_NAME_MAX + 1];
    memcpy(z, name, len);
    z[len] = '\0';
    xSemaphoreTake(s_rename, portMAX_DELAY);
    bool saved = config_set_name(z) == ESP_OK;
    xSemaphoreGive(s_rename);
    if (!saved) {
        ESP_LOGE(TAG, "name persist failed");
        return API_ERR_STORAGE;
    }
    publish(&(api_event_t){ .kind = API_EVENT_NAME });   // subscribers read the name, so a racing rename can't go stale
    ESP_LOGI(TAG, "name %s", len ? "set" : "cleared");
    return API_OK;
}

void api_policy_get(port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t *system) {
    ports_get_policies(ports);
    *system = ports_get_system_policy();
}

api_err_t api_policy_set(const port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t system) {
    if (system > PORT_POLICY_LAST_STATE) return API_ERR_BAD_ARG;   // the system policy can't inherit
    for (size_t i = 0; i < PORTS_COUNT; i++)
        if (ports[i] > PORT_POLICY_INHERIT) return API_ERR_BAD_ARG;
    port_power_on_policy_t before[PORTS_COUNT];
    ports_get_policies(before);
    esp_err_t err = ports_set_policies(ports);
    if (err == ESP_OK) {
        err = ports_set_system_policy(system);
        if (err != ESP_OK && ports_set_policies(before) != ESP_OK) {
            ESP_LOGE(TAG, "policy rollback failed: per-port policies changed, system policy didn't");
            publish(&(api_event_t){ .kind = API_EVENT_POLICY });   // the truth, half-applied
        }
    }
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "policy persist failed err=%d", err);
        return API_ERR_STORAGE;
    }
    publish(&(api_event_t){ .kind = API_EVENT_POLICY });
    return API_OK;
}
