#ifndef _ESP_OTA_OPS_H_
#define _ESP_OTA_OPS_H_

#include <stddef.h>
#include <stdint.h>

#include "esp_app_desc.h"
#include "esp_err.h"
#include "esp_partition.h"

#define OTA_SIZE_UNKNOWN            0xffffffffU
#define OTA_WITH_SEQUENTIAL_WRITES  0xfffffffeU
#define ESP_ERR_OTA_VALIDATE_FAILED 0x1503

typedef uint32_t esp_ota_handle_t;

extern const esp_partition_t *g_stub_ota_next_part;
extern esp_err_t g_stub_ota_begin_err, g_stub_ota_write_err, g_stub_ota_end_err,
                 g_stub_ota_set_boot_err, g_stub_ota_mark_valid_err;
extern int g_stub_ota_begin_calls, g_stub_ota_write_calls, g_stub_ota_end_calls,
           g_stub_ota_set_boot_calls, g_stub_ota_abort_calls, g_stub_ota_mark_valid_calls;
extern size_t g_stub_ota_written;
extern size_t g_stub_ota_begin_size;

const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *start);
esp_err_t esp_ota_begin(const esp_partition_t *p, size_t size, esp_ota_handle_t *out);
esp_err_t esp_ota_write(esp_ota_handle_t h, const void *data, size_t len);
esp_err_t esp_ota_end(esp_ota_handle_t h);
esp_err_t esp_ota_abort(esp_ota_handle_t h);
esp_err_t esp_ota_set_boot_partition(const esp_partition_t *p);
esp_err_t esp_ota_mark_app_valid_cancel_rollback(void);

#endif
