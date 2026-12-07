#include "ota.h"

const char  *g_fake_ota_version    = "1.2.3";
ota_result_t g_fake_ota_begin_ret  = OTA_RESULT_OK;
ota_result_t g_fake_ota_write_ret  = OTA_RESULT_OK;
ota_result_t g_fake_ota_end_ret    = OTA_RESULT_OK;

int      g_fake_ota_begin_calls    = 0;
int      g_fake_ota_write_calls    = 0;
int      g_fake_ota_end_calls      = 0;
int      g_fake_ota_abort_calls    = 0;
uint32_t g_fake_ota_last_total     = 0;
size_t   g_fake_ota_last_write_len = 0;

esp_err_t   ota_init(void)    { return 0; }
const char *ota_version(void) { return g_fake_ota_version; }

const void  *g_fake_ota_last_owner;

ota_result_t ota_begin(const void *owner, uint32_t total_size) {
    g_fake_ota_begin_calls++;
    g_fake_ota_last_owner = owner;
    g_fake_ota_last_total = total_size;
    return g_fake_ota_begin_ret;
}

ota_result_t ota_write(const void *owner, const uint8_t *data, size_t len) {
    (void)owner; (void)data;
    g_fake_ota_write_calls++;
    g_fake_ota_last_write_len = len;
    return g_fake_ota_write_ret;
}

ota_result_t ota_end(const void *owner) {
    (void)owner;
    g_fake_ota_end_calls++;
    return g_fake_ota_end_ret;
}

void ota_abort(const void *owner) { (void)owner; g_fake_ota_abort_calls++; }
