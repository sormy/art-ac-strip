#include <stddef.h>

#include "esp_app_desc.h"
#include "esp_ota_ops.h"

esp_app_desc_t g_stub_app_desc = { .version = "0.0.0" };

const esp_app_desc_t *esp_app_get_description(void) { return &g_stub_app_desc; }

const esp_partition_t *g_stub_ota_next_part = NULL;

esp_err_t g_stub_ota_begin_err      = 0;
esp_err_t g_stub_ota_write_err      = 0;
esp_err_t g_stub_ota_end_err        = 0;
esp_err_t g_stub_ota_set_boot_err   = 0;
esp_err_t g_stub_ota_mark_valid_err = 0;

int g_stub_ota_begin_calls    = 0;
int g_stub_ota_write_calls    = 0;
int g_stub_ota_end_calls      = 0;
int g_stub_ota_set_boot_calls = 0;
int g_stub_ota_abort_calls    = 0;
int g_stub_ota_mark_valid_calls = 0;
size_t g_stub_ota_written     = 0;
size_t g_stub_ota_begin_size  = 0;

const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *start) {
    (void)start;
    return g_stub_ota_next_part;
}

esp_err_t esp_ota_begin(const esp_partition_t *p, size_t size, esp_ota_handle_t *out) {
    (void)p;
    g_stub_ota_begin_calls++;
    g_stub_ota_begin_size = size;
    *out = 1;
    return g_stub_ota_begin_err;
}

esp_err_t esp_ota_write(esp_ota_handle_t h, const void *data, size_t len) {
    (void)h; (void)data;
    g_stub_ota_write_calls++;
    g_stub_ota_written += len;
    return g_stub_ota_write_err;
}

esp_err_t esp_ota_end(esp_ota_handle_t h) {
    (void)h;
    g_stub_ota_end_calls++;
    return g_stub_ota_end_err;
}

esp_err_t esp_ota_abort(esp_ota_handle_t h) {
    (void)h;
    g_stub_ota_abort_calls++;
    return 0;
}

esp_err_t esp_ota_set_boot_partition(const esp_partition_t *p) {
    (void)p;
    g_stub_ota_set_boot_calls++;
    return g_stub_ota_set_boot_err;
}

esp_err_t esp_ota_mark_app_valid_cancel_rollback(void) {
    g_stub_ota_mark_valid_calls++;
    return g_stub_ota_mark_valid_err;
}
