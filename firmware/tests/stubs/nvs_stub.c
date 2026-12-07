#include "nvs.h"
#include "nvs_flash.h"

#include <string.h>

#define MAX_ENTRIES 16
#define MAX_KEY     16
#define MAX_VAL     256   // fits the open+hmac-cmd secret table blob (6 × 32 B)

typedef struct {
    int     used;
    char    key[MAX_KEY];
    uint8_t val[MAX_VAL];
    size_t  len;
} entry_t;

static entry_t s_store[MAX_ENTRIES];

int g_stub_nvs_open_err          = 0;
int g_stub_nvs_set_blob_err      = 0;
int g_stub_nvs_set_u64_err       = 0;
int g_stub_nvs_erase_all_calls   = 0;
int g_stub_nvs_set_str_err       = 0;
int g_stub_nvs_flash_init_err    = 0;
int g_stub_nvs_flash_erase_calls = 0;

void nvs_stub_reset(void) {
    memset(s_store, 0, sizeof s_store);
    g_stub_nvs_open_err          = 0;
    g_stub_nvs_set_blob_err      = 0;
    g_stub_nvs_set_u64_err       = 0;
    g_stub_nvs_erase_all_calls   = 0;
    g_stub_nvs_set_str_err       = 0;
    g_stub_nvs_flash_init_err    = 0;
    g_stub_nvs_flash_erase_calls = 0;
}

static entry_t *find(const char *key) {
    for (int i = 0; i < MAX_ENTRIES; i++) {
        if (s_store[i].used && strcmp(s_store[i].key, key) == 0) return &s_store[i];
    }
    return NULL;
}

static entry_t *get_or_alloc(const char *key) {
    entry_t *e = find(key);
    if (e) return e;
    for (int i = 0; i < MAX_ENTRIES; i++) {
        if (!s_store[i].used) {
            s_store[i].used = 1;
            strncpy(s_store[i].key, key, MAX_KEY - 1);
            return &s_store[i];
        }
    }
    return NULL;
}

esp_err_t nvs_open(const char *ns, nvs_open_mode_t mode, nvs_handle_t *out) {
    (void)ns; (void)mode;
    *out = 1;
    return g_stub_nvs_open_err;
}

void nvs_close(nvs_handle_t h) { (void)h; }

esp_err_t nvs_get_u8(nvs_handle_t h, const char *key, uint8_t *out) {
    (void)h;
    entry_t *e = find(key);
    if (!e || e->len != 1) return ESP_ERR_NVS_NOT_FOUND;
    *out = e->val[0];
    return ESP_OK;
}

esp_err_t nvs_set_u8(nvs_handle_t h, const char *key, uint8_t val) {
    (void)h;
    entry_t *e = get_or_alloc(key);
    if (!e) return ESP_FAIL;
    e->val[0] = val;
    e->len = 1;
    return ESP_OK;
}

esp_err_t nvs_get_u16(nvs_handle_t h, const char *key, uint16_t *out) {
    (void)h;
    entry_t *e = find(key);
    if (!e || e->len != sizeof *out) return ESP_ERR_NVS_NOT_FOUND;
    memcpy(out, e->val, sizeof *out);
    return ESP_OK;
}

esp_err_t nvs_set_u16(nvs_handle_t h, const char *key, uint16_t val) {
    (void)h;
    entry_t *e = get_or_alloc(key);
    if (!e) return ESP_FAIL;
    memcpy(e->val, &val, sizeof val);
    e->len = sizeof val;
    return ESP_OK;
}

esp_err_t nvs_get_u64(nvs_handle_t h, const char *key, uint64_t *out) {
    (void)h;
    entry_t *e = find(key);
    if (!e || e->len != sizeof *out) return ESP_ERR_NVS_NOT_FOUND;
    memcpy(out, e->val, sizeof *out);
    return ESP_OK;
}

esp_err_t nvs_set_u64(nvs_handle_t h, const char *key, uint64_t val) {
    if (g_stub_nvs_set_u64_err) return g_stub_nvs_set_u64_err;
    (void)h;
    entry_t *e = get_or_alloc(key);
    if (!e) return ESP_FAIL;
    memcpy(e->val, &val, sizeof val);
    e->len = sizeof val;
    return ESP_OK;
}

esp_err_t nvs_get_blob(nvs_handle_t h, const char *key, void *out, size_t *len) {
    (void)h;
    entry_t *e = find(key);
    if (!e) return ESP_ERR_NVS_NOT_FOUND;
    if (*len < e->len) return ESP_FAIL;
    memcpy(out, e->val, e->len);
    *len = e->len;
    return ESP_OK;
}

esp_err_t nvs_set_blob(nvs_handle_t h, const char *key, const void *val, size_t len) {
    if (g_stub_nvs_set_blob_err) return g_stub_nvs_set_blob_err;
    (void)h;
    if (len > MAX_VAL) return ESP_FAIL;
    entry_t *e = get_or_alloc(key);
    if (!e) return ESP_FAIL;
    memcpy(e->val, val, len);
    e->len = len;
    return ESP_OK;
}

esp_err_t nvs_get_str(nvs_handle_t h, const char *key, char *out, size_t *len) {
    return nvs_get_blob(h, key, out, len);   // stored with its terminator
}

esp_err_t nvs_set_str(nvs_handle_t h, const char *key, const char *val) {
    if (g_stub_nvs_set_str_err) return g_stub_nvs_set_str_err;
    return nvs_set_blob(h, key, val, strlen(val) + 1);
}

esp_err_t nvs_erase_key(nvs_handle_t h, const char *key) {
    (void)h;
    entry_t *e = find(key);
    if (!e) return ESP_ERR_NVS_NOT_FOUND;
    memset(e, 0, sizeof *e);
    return ESP_OK;
}

esp_err_t nvs_erase_all(nvs_handle_t h) {
    (void)h;
    g_stub_nvs_erase_all_calls++;
    memset(s_store, 0, sizeof s_store);
    return ESP_OK;
}

esp_err_t nvs_commit(nvs_handle_t h) { (void)h; return ESP_OK; }

esp_err_t nvs_flash_init(void) { return g_stub_nvs_flash_init_err; }

esp_err_t nvs_flash_erase(void) {
    g_stub_nvs_flash_erase_calls++;
    memset(s_store, 0, sizeof s_store);
    return ESP_OK;
}
