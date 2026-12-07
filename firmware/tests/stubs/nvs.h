#ifndef _NVS_H_
#define _NVS_H_

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#define ESP_ERR_NVS_NOT_FOUND  0x1102

typedef uint32_t nvs_handle_t;
typedef enum { NVS_READONLY = 0, NVS_READWRITE = 1 } nvs_open_mode_t;

extern int g_stub_nvs_open_err;
extern int g_stub_nvs_erase_all_calls;
extern int g_stub_nvs_set_str_err;
void nvs_stub_reset(void);   // clear in-memory store + counters

esp_err_t nvs_open    (const char *ns, nvs_open_mode_t mode, nvs_handle_t *out);
void      nvs_close   (nvs_handle_t h);
esp_err_t nvs_get_u8  (nvs_handle_t h, const char *key, uint8_t *out);
esp_err_t nvs_set_u8  (nvs_handle_t h, const char *key, uint8_t val);
esp_err_t nvs_get_u16 (nvs_handle_t h, const char *key, uint16_t *out);
esp_err_t nvs_set_u16 (nvs_handle_t h, const char *key, uint16_t val);
esp_err_t nvs_get_u64 (nvs_handle_t h, const char *key, uint64_t *out);
esp_err_t nvs_set_u64 (nvs_handle_t h, const char *key, uint64_t val);
esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len);
esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *val, size_t len);
esp_err_t nvs_get_str (nvs_handle_t h, const char *key, char *out, size_t *len);
esp_err_t nvs_set_str (nvs_handle_t h, const char *key, const char *val);
esp_err_t nvs_erase_key(nvs_handle_t h, const char *key);
esp_err_t nvs_erase_all(nvs_handle_t h);
esp_err_t nvs_commit  (nvs_handle_t h);

#endif
