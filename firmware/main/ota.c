#include "ota.h"

#include <stdio.h>
#include <string.h>

#include <esp_app_desc.h>
#include <esp_log.h>
#include <esp_ota_ops.h>

#include "ota_sm.h"

static const char *TAG = "ota";

static ota_sm_t            s_sm;
static esp_ota_handle_t    s_handle;
static const esp_partition_t *s_part;
static char                s_version[32];

esp_err_t ota_init(void) {
    ota_sm_reset(&s_sm);
    const esp_app_desc_t *desc = esp_app_get_description();
    snprintf(s_version, sizeof s_version, "%s", desc->version);
    // A freshly-OTA'd image boots PENDING_VERIFY; reaching here is our self-test.
    esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
    if (err != ESP_OK) ESP_LOGW(TAG, "mark_app_valid: %s", esp_err_to_name(err));
    ESP_LOGI(TAG, "running %s", s_version);
    return ESP_OK;
}

const char *ota_version(void) { return s_version; }

ota_result_t ota_begin(uint32_t total_size) {
    s_part = esp_ota_get_next_update_partition(NULL);
    if (s_part == NULL) return OTA_RESULT_NO_SLOT;
    if (ota_sm_begin(&s_sm, total_size, s_part->size) != OTA_SM_OK) return OTA_RESULT_BAD_SIZE;
    // Passing total_size erases the whole image region up front — seconds of blocked host task that
    // starve the radio past the supervision timeout and drop EVERY link. Sequential-writes mode
    // erases per-sector during the (ota_sm-ordered) writes instead: many ~ms pauses, no dropouts.
    if (esp_ota_begin(s_part, OTA_WITH_SEQUENTIAL_WRITES, &s_handle) != ESP_OK) {
        ota_sm_reset(&s_sm);
        return OTA_RESULT_FLASH;
    }
    ESP_LOGI(TAG, "begin %u B → %s", (unsigned)total_size, s_part->label);
    return OTA_RESULT_OK;
}

ota_result_t ota_write(const uint8_t *data, size_t len) {
    ota_sm_err_t e = ota_sm_write(&s_sm, (uint32_t)len);
    if (e == OTA_SM_ERR_STATE) return OTA_RESULT_STATE;
    if (e == OTA_SM_ERR_OVERFLOW) return OTA_RESULT_OVERFLOW;
    if (esp_ota_write(s_handle, data, len) != ESP_OK) {
        esp_ota_abort(s_handle);
        ota_sm_reset(&s_sm);
        return OTA_RESULT_FLASH;
    }
    return OTA_RESULT_OK;
}

ota_result_t ota_end(void) {
    if (ota_sm_end(&s_sm) != OTA_SM_OK) return OTA_RESULT_INCOMPLETE;
    if (esp_ota_end(s_handle) != ESP_OK) {
        ota_sm_reset(&s_sm);
        return OTA_RESULT_VALIDATE;
    }
    if (esp_ota_set_boot_partition(s_part) != ESP_OK) {
        ota_sm_reset(&s_sm);
        return OTA_RESULT_FLASH;
    }
    ota_sm_reset(&s_sm);
    ESP_LOGI(TAG, "image staged on %s; reboot to apply", s_part->label);
    return OTA_RESULT_OK;
}

void ota_abort(void) {
    if (ota_sm_active(&s_sm)) {
        esp_ota_abort(s_handle);
        ota_sm_reset(&s_sm);
    }
}
