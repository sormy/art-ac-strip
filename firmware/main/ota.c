#include "ota.h"

#include <stdio.h>
#include <string.h>

#include <esp_app_desc.h>
#include <esp_log.h>
#include <esp_ota_ops.h>
#include <freertos/FreeRTOS.h>

#include "ota_sm.h"

static const char *TAG = "ota";

static ota_sm_t            s_sm;
static esp_ota_handle_t    s_handle;
static const esp_partition_t *s_part;
static char                s_version[sizeof ((esp_app_desc_t *)0)->version];
static const void         *s_owner;
static portMUX_TYPE        s_mux = portMUX_INITIALIZER_UNLOCKED;   // session state; flash IO stays outside

static void release(void) {
    portENTER_CRITICAL(&s_mux);
    ota_sm_reset(&s_sm);
    portEXIT_CRITICAL(&s_mux);
}

esp_err_t ota_init(void) {
    release();
    const esp_app_desc_t *desc = esp_app_get_description();
    snprintf(s_version, sizeof s_version, "%s", desc->version);
    // A freshly-OTA'd image boots PENDING_VERIFY; reaching here is our self-test.
    esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
    if (err != ESP_OK) ESP_LOGW(TAG, "mark_app_valid: %s", esp_err_to_name(err));
    ESP_LOGI(TAG, "running %s", s_version);
    return ESP_OK;
}

const char *ota_version(void) { return s_version; }

ota_result_t ota_begin(const void *owner, uint32_t total_size) {
    const esp_partition_t *part = esp_ota_get_next_update_partition(NULL);
    if (part == NULL) return OTA_RESULT_NO_SLOT;
    portENTER_CRITICAL(&s_mux);
    bool restart = ota_sm_active(&s_sm);
    ota_result_t r = OTA_RESULT_OK;
    if (restart && s_owner != owner) r = OTA_RESULT_BUSY;
    else if (ota_sm_begin(&s_sm, total_size, part->size) != OTA_SM_OK) r = OTA_RESULT_BAD_SIZE;
    else s_owner = owner;
    portEXIT_CRITICAL(&s_mux);
    if (r != OTA_RESULT_OK) return r;
    if (restart) esp_ota_abort(s_handle);   // the owner starting over: free the old handle first
    s_part = part;
    // Passing total_size erases the whole image region up front — seconds of blocked host task that
    // starve the radio past the supervision timeout and drop EVERY link. Sequential-writes mode
    // erases per-sector during the (ota_sm-ordered) writes instead: many ~ms pauses, no dropouts.
    if (esp_ota_begin(s_part, OTA_WITH_SEQUENTIAL_WRITES, &s_handle) != ESP_OK) {
        release();
        return OTA_RESULT_FLASH;
    }
    ESP_LOGI(TAG, "begin %u B → %s", (unsigned)total_size, s_part->label);
    return OTA_RESULT_OK;
}

// Under s_mux: a live session someone else began.
static bool foreign(const void *owner) { return ota_sm_active(&s_sm) && s_owner != owner; }

ota_result_t ota_write(const void *owner, const uint8_t *data, size_t len) {
    portENTER_CRITICAL(&s_mux);
    bool busy = foreign(owner);
    ota_sm_err_t e = busy ? OTA_SM_OK : ota_sm_write(&s_sm, (uint32_t)len);
    portEXIT_CRITICAL(&s_mux);
    if (busy) return OTA_RESULT_BUSY;
    if (e == OTA_SM_ERR_STATE) return OTA_RESULT_STATE;
    if (e == OTA_SM_ERR_OVERFLOW) return OTA_RESULT_OVERFLOW;
    esp_err_t err = esp_ota_write(s_handle, data, len);
    if (err != ESP_OK) {
        esp_ota_abort(s_handle);
        release();
        return err == ESP_ERR_OTA_VALIDATE_FAILED ? OTA_RESULT_VALIDATE : OTA_RESULT_FLASH;   // a bad header
    }
    return OTA_RESULT_OK;
}

ota_result_t ota_end(const void *owner) {
    portENTER_CRITICAL(&s_mux);
    bool busy = foreign(owner);
    ota_sm_err_t e = busy ? OTA_SM_OK : ota_sm_end(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    if (busy) return OTA_RESULT_BUSY;
    if (e == OTA_SM_ERR_STATE) return OTA_RESULT_STATE;
    if (e != OTA_SM_OK) return OTA_RESULT_INCOMPLETE;
    ota_result_t r = OTA_RESULT_OK;
    if (esp_ota_end(s_handle) != ESP_OK) r = OTA_RESULT_VALIDATE;
    else if (esp_ota_set_boot_partition(s_part) != ESP_OK) r = OTA_RESULT_FLASH;
    release();
    if (r == OTA_RESULT_OK) ESP_LOGI(TAG, "image staged on %s; reboot to apply", s_part->label);
    return r;
}

void ota_abort(const void *owner) {
    portENTER_CRITICAL(&s_mux);
    bool active = ota_sm_active(&s_sm) && s_owner == owner;
    esp_ota_handle_t handle = s_handle;   // read before the reset frees the session to another begin
    if (active) ota_sm_reset(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    if (active) esp_ota_abort(handle);
}
