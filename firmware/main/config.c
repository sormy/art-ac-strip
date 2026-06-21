#include "config.h"

#include <string.h>

#include <esp_app_desc.h>
#include <esp_check.h>
#include <esp_log.h>
#include <nvs.h>
#include <nvs_flash.h>
#include <sdkconfig.h>

#define NVS_NS          "acstrip"
#define KEY_SCHEMA      "schema"
#define KEY_DEFAULTS    "defaults"
#define KEY_LAST_STATE  "laststate"
#define KEY_SYS_POLICY  "syspolicy"
#define KEY_FW_ID       "fwid"
#define SCHEMA_VERSION  2u

#if CONFIG_APP_PORT_DEFAULT_POLICY_ON
#define FACTORY_SYSTEM_POLICY PORT_DEFAULT_ON
#elif CONFIG_APP_PORT_DEFAULT_POLICY_LAST
#define FACTORY_SYSTEM_POLICY PORT_DEFAULT_LAST_STATE
#else
#define FACTORY_SYSTEM_POLICY PORT_DEFAULT_OFF
#endif

static const char *TAG = "config";

static nvs_handle_t   s_nvs;
static port_default_t s_defaults[PORTS_COUNT];
static port_default_t s_system_default;
static uint8_t        s_last_state;

void config_get_defaults(port_default_t out[PORTS_COUNT]) {
    memcpy(out, s_defaults, sizeof s_defaults);
}

uint8_t config_get_last_state(void) {
    return s_last_state;
}

port_default_t config_get_system_default(void) {
    return s_system_default;
}

static void load_defaults_from_nvs(void) {
    uint8_t blob[PORTS_COUNT];
    size_t  len = sizeof blob;
    if (nvs_get_blob(s_nvs, KEY_DEFAULTS, blob, &len) == ESP_OK && len == PORTS_COUNT) {
        for (uint8_t i = 0; i < PORTS_COUNT; i++) {
            s_defaults[i] = (blob[i] <= PORT_DEFAULT_SYSTEM)
                          ? (port_default_t)blob[i] : PORT_DEFAULT_OFF;
        }
    }
    uint8_t sp = 0;
    if (nvs_get_u8(s_nvs, KEY_SYS_POLICY, &sp) == ESP_OK && sp <= PORT_DEFAULT_LAST_STATE) {
        s_system_default = (port_default_t)sp;
    }
    uint8_t ls = 0;
    if (nvs_get_u8(s_nvs, KEY_LAST_STATE, &ls) == ESP_OK) {
        s_last_state = ls & PORTS_MASK_ALL;
    }
}

esp_err_t config_init(void) {
    for (uint8_t i = 0; i < PORTS_COUNT; i++) s_defaults[i] = PORT_DEFAULT_SYSTEM;
    s_system_default = FACTORY_SYSTEM_POLICY;
    s_last_state = 0;

    ESP_RETURN_ON_ERROR(nvs_open(NVS_NS, NVS_READWRITE, &s_nvs), TAG, "nvs_open");

    uint8_t schema = 0;
    if (nvs_get_u8(s_nvs, KEY_SCHEMA, &schema) == ESP_OK && schema == SCHEMA_VERSION) {
        load_defaults_from_nvs();
    } else {
        ESP_RETURN_ON_ERROR(nvs_erase_all(s_nvs), TAG, "erase");   // first boot or version bump
        ESP_RETURN_ON_ERROR(nvs_set_u8(s_nvs, KEY_SCHEMA, SCHEMA_VERSION), TAG, "set schema");
        ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit schema");
    }
    ESP_LOGI(TAG, "init system_default=%d last_state=0x%02x", s_system_default, s_last_state);
    return ESP_OK;
}

esp_err_t config_set_defaults(const port_default_t in[PORTS_COUNT]) {
    uint8_t blob[PORTS_COUNT];
    for (uint8_t i = 0; i < PORTS_COUNT; i++) blob[i] = (uint8_t)in[i];
    ESP_RETURN_ON_ERROR(nvs_set_blob(s_nvs, KEY_DEFAULTS, blob, sizeof blob), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    memcpy(s_defaults, in, sizeof s_defaults);
    return ESP_OK;
}

esp_err_t config_set_system_default(port_default_t policy) {
    if (policy > PORT_DEFAULT_LAST_STATE) policy = PORT_DEFAULT_OFF;   // system policy is off/on/last
    ESP_RETURN_ON_ERROR(nvs_set_u8(s_nvs, KEY_SYS_POLICY, (uint8_t)policy), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    s_system_default = policy;
    return ESP_OK;
}

esp_err_t config_set_last_state(uint8_t mask) {
    mask &= PORTS_MASK_ALL;
    ESP_RETURN_ON_ERROR(nvs_set_u8(s_nvs, KEY_LAST_STATE, mask), TAG, "set");
    ESP_RETURN_ON_ERROR(nvs_commit(s_nvs), TAG, "commit");
    s_last_state = mask;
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
