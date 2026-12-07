#include "config.h"

#include <string.h>

#include <esp_app_desc.h>
#include <esp_check.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <nvs.h>
#include <nvs_flash.h>
#include <sdkconfig.h>

#define NVS_NS          "acstrip"
#define KEY_SCHEMA      "schema"
#define KEY_POLICIES    "policies"
#define KEY_LAST_STATE  "laststate"
#define KEY_SYS_POLICY  "syspolicy"
#define KEY_FW_ID       "fwid"
#define KEY_NAME        "name"
#define SCHEMA_VERSION  4u   // 4: last_state is a ceil(N/8)-byte blob (was a u16)

#if CONFIG_APP_FACTORY_SYSTEM_POLICY_ON
#define FACTORY_SYSTEM_POLICY PORT_POLICY_ON
#elif CONFIG_APP_FACTORY_SYSTEM_POLICY_LAST
#define FACTORY_SYSTEM_POLICY PORT_POLICY_LAST_STATE
#else
#define FACTORY_SYSTEM_POLICY PORT_POLICY_OFF
#endif

static const char *TAG = "config";

static nvs_handle_t            s_nvs;
static SemaphoreHandle_t       s_mux;   // guards all mutable runtime state below, on any core count
static port_power_on_policy_t  s_policies[PORTS_COUNT];
static port_power_on_policy_t  s_system_policy;
static port_mask_t             s_last_state;
static char                    s_name[CONFIG_NAME_MAX + 1];

// The setters (host task) and getters (ports-commit task) run on different tasks — and on a dual-core
// ESP32, different cores — so every shared read/write goes through s_mux: it provides the memory
// barrier a bare read can't, and stops the array copy from tearing. Don't assume a single core.

void config_get_policies(port_power_on_policy_t out[PORTS_COUNT]) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    memcpy(out, s_policies, sizeof s_policies);
    xSemaphoreGive(s_mux);
}

port_mask_t config_get_last_state(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    port_mask_t v = s_last_state;
    xSemaphoreGive(s_mux);
    return v;
}

port_power_on_policy_t config_get_system_policy(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    port_power_on_policy_t v = s_system_policy;
    xSemaphoreGive(s_mux);
    return v;
}

static void load_policies_from_nvs(void) {
    uint8_t blob[PORTS_COUNT];
    size_t  len = sizeof blob;
    if (nvs_get_blob(s_nvs, KEY_POLICIES, blob, &len) == ESP_OK && len == PORTS_COUNT) {
        for (uint8_t i = 0; i < PORTS_COUNT; i++) {
            s_policies[i] = (blob[i] <= PORT_POLICY_INHERIT)
                          ? (port_power_on_policy_t)blob[i] : PORT_POLICY_OFF;
        }
    }
    uint8_t sp = 0;
    if (nvs_get_u8(s_nvs, KEY_SYS_POLICY, &sp) == ESP_OK && sp <= PORT_POLICY_LAST_STATE) {
        s_system_policy = (port_power_on_policy_t)sp;
    }
    size_t name_len = sizeof s_name;
    if (nvs_get_str(s_nvs, KEY_NAME, s_name, &name_len) != ESP_OK) s_name[0] = '\0';
    port_mask_t ls = port_mask_zero();
    size_t ls_len = PORTS_MASK_BYTES;
    if (nvs_get_blob(s_nvs, KEY_LAST_STATE, ls.b, &ls_len) == ESP_OK && ls_len == PORTS_MASK_BYTES
        && port_mask_within_n(&ls)) {
        s_last_state = ls;
    }
}

esp_err_t config_init(void) {
    if (s_mux == NULL) {   // idempotent: don't leak the mutex if init runs twice (tests reinit)
        s_mux = xSemaphoreCreateMutex();
        if (s_mux == NULL) return ESP_ERR_NO_MEM;
    }
    for (uint8_t i = 0; i < PORTS_COUNT; i++) s_policies[i] = PORT_POLICY_INHERIT;
    s_system_policy = FACTORY_SYSTEM_POLICY;
    s_last_state = port_mask_zero();
    s_name[0] = '\0';

    ESP_RETURN_ON_ERROR(nvs_open(NVS_NS, NVS_READWRITE, &s_nvs), TAG, "nvs_open");

    uint8_t schema = 0;
    if (nvs_get_u8(s_nvs, KEY_SCHEMA, &schema) == ESP_OK && schema == SCHEMA_VERSION) {
        load_policies_from_nvs();
    } else {
        ESP_RETURN_ON_ERROR(nvs_erase_all(s_nvs), TAG, "erase");   // first boot or version bump
        ESP_RETURN_ON_ERROR(nvs_set_u8(s_nvs, KEY_SCHEMA, SCHEMA_VERSION), TAG, "set schema");
        ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit schema");
    }
    ESP_LOGI(TAG, "init system_policy=%d last_state=0x%08lx",
             s_system_policy, (unsigned long)port_mask_lo32(&s_last_state));
    return ESP_OK;
}

esp_err_t config_set_policies(const port_power_on_policy_t in[PORTS_COUNT]) {
    uint8_t blob[PORTS_COUNT];
    for (uint8_t i = 0; i < PORTS_COUNT; i++) blob[i] = (uint8_t)in[i];
    ESP_RETURN_ON_ERROR(nvs_set_blob(s_nvs, KEY_POLICIES, blob, sizeof blob), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    xSemaphoreTake(s_mux, portMAX_DELAY);
    memcpy(s_policies, in, sizeof s_policies);
    xSemaphoreGive(s_mux);
    return ESP_OK;
}

esp_err_t config_set_system_policy(port_power_on_policy_t policy) {
    if (policy > PORT_POLICY_LAST_STATE) policy = PORT_POLICY_OFF;   // system policy is off/on/last
    ESP_RETURN_ON_ERROR(nvs_set_u8(s_nvs, KEY_SYS_POLICY, (uint8_t)policy), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    xSemaphoreTake(s_mux, portMAX_DELAY);
    s_system_policy = policy;
    xSemaphoreGive(s_mux);
    return ESP_OK;
}

esp_err_t config_set_last_state(port_mask_t mask) {
    ESP_RETURN_ON_ERROR(nvs_set_blob(s_nvs, KEY_LAST_STATE, mask.b, PORTS_MASK_BYTES), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    xSemaphoreTake(s_mux, portMAX_DELAY);
    s_last_state = mask;
    xSemaphoreGive(s_mux);
    return ESP_OK;
}

void config_get_name(char out[CONFIG_NAME_MAX + 1]) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    memcpy(out, s_name, sizeof s_name);
    xSemaphoreGive(s_mux);
}

esp_err_t config_set_name(const char *name) {
    if (strlen(name) > CONFIG_NAME_MAX) return ESP_ERR_INVALID_ARG;
    esp_err_t err = *name ? nvs_set_str(s_nvs, KEY_NAME, name) : nvs_erase_key(s_nvs, KEY_NAME);
    if (err == ESP_ERR_NVS_NOT_FOUND) err = ESP_OK;   // clearing an unset name
    ESP_RETURN_ON_ERROR(err, TAG, "set name");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    xSemaphoreTake(s_mux, portMAX_DELAY);
    strcpy(s_name, name);
    xSemaphoreGive(s_mux);
    return ESP_OK;
}

bool config_firmware_changed(void) {
    const esp_app_desc_t *desc = esp_app_get_description();
    uint8_t stored[sizeof desc->app_elf_sha256];
    size_t  len = sizeof stored;
    bool changed = nvs_get_blob(s_nvs, KEY_FW_ID, stored, &len) != ESP_OK ||
                   len != sizeof stored ||
                   memcmp(stored, desc->app_elf_sha256, sizeof stored) != 0;
    if (changed) {
        esp_err_t e = nvs_set_blob(s_nvs, KEY_FW_ID, desc->app_elf_sha256, sizeof desc->app_elf_sha256);
        if (e == ESP_OK) nvs_commit(s_nvs);
        else ESP_LOGW(TAG, "fw-id persist failed: %s", esp_err_to_name(e));
    }
    return changed;
}

esp_err_t config_factory_reset(void) {
    nvs_close(s_nvs);
    return nvs_flash_erase();
}
