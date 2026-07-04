#include "auth.h"

#include <string.h>

#include <sdkconfig.h>

#include <esp_log.h>
#include <nvs.h>
#include <psa/crypto.h>

#define NVS_NS    "acstrip_sec"
#define KEY_BLOB  "secrets"
#define KEY_NEXT  "next"        // ring-buffer eviction cursor (evict mode only)
#define KEY_CTR   "counter"     // reserve-ahead replay floor (persisted in jumps, not per write)

// Persist the counter only once per this many accepted commands; on boot we resume from the
// reserved-ahead value, so a power cut can only ever skip the counter forward, never reuse one.
#define COUNTER_RESERVE 64

static const char *TAG = "auth";

static uint8_t      s_secrets[AUTH_MAX_SECRETS][AUTH_SECRET_LEN];
static uint8_t      s_count;
static uint8_t      s_next;          // next slot to overwrite once the table is full
static uint64_t     s_counter;       // highest counter honoured
static uint64_t     s_counter_floor; // value persisted to NVS (s_counter has reached up to here)
static nvs_handle_t s_nvs;

esp_err_t auth_init(void) {
    s_count = 0;
    s_next = 0;
    s_counter = 0;
    s_counter_floor = 0;
    psa_crypto_init();   // idempotent; HMAC lives in PSA on mbedtls 4
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &s_nvs);
    if (err != ESP_OK) return err;
    size_t len = sizeof s_secrets;
    if (nvs_get_blob(s_nvs, KEY_BLOB, s_secrets, &len) == ESP_OK && len % AUTH_SECRET_LEN == 0) {
        s_count = (uint8_t)(len / AUTH_SECRET_LEN);
    }
    uint8_t next = 0;
    if (nvs_get_u8(s_nvs, KEY_NEXT, &next) == ESP_OK && next < AUTH_MAX_SECRETS) s_next = next;
    nvs_get_u64(s_nvs, KEY_CTR, &s_counter);   // absent → 0
    s_counter_floor = s_counter;               // already reserved ahead at last persist
    ESP_LOGI(TAG, "%u secret(s) enrolled, counter floor %llu", s_count, (unsigned long long)s_counter);
    return ESP_OK;
}

// Don't leak the match position via timing: OR every byte, no early-out.
static bool const_time_eq(const uint8_t *a, const uint8_t *b, size_t n) {
    uint8_t diff = 0;
    for (size_t i = 0; i < n; i++) diff |= (uint8_t)(a[i] ^ b[i]);
    return diff == 0;
}

static bool already_have(const uint8_t secret[AUTH_SECRET_LEN]) {
    for (uint8_t i = 0; i < s_count; i++) {
        if (const_time_eq(s_secrets[i], secret, AUTH_SECRET_LEN)) return true;   // per-byte const-time, like auth_check
    }
    return false;
}

static bool persist_secrets(void) {
    return nvs_set_blob(s_nvs, KEY_BLOB, s_secrets, (size_t)s_count * AUTH_SECRET_LEN) == ESP_OK &&
           nvs_set_u8(s_nvs, KEY_NEXT, s_next) == ESP_OK &&
           nvs_commit(s_nvs) == ESP_OK;
}

bool auth_enroll(const uint8_t secret[AUTH_SECRET_LEN]) {
    if (already_have(secret)) return true;            // re-enroll = no-op, like re-bonding

    uint8_t idx;
    if (s_count < AUTH_MAX_SECRETS) {
        idx = s_count++;
    } else {
#if CONFIG_APP_BLE_HMAC_EVICT_OLDEST
        idx = s_next;                                 // rolling allow-list: overwrite the oldest
        s_next = (uint8_t)((s_next + 1) % AUTH_MAX_SECRETS);
        ESP_LOGW(TAG, "table full — evicting oldest secret in slot %u", idx);
#else
        ESP_LOGW(TAG, "table full");
        return false;
#endif
    }
    memcpy(s_secrets[idx], secret, AUTH_SECRET_LEN);
    if (!persist_secrets()) { ESP_LOGE(TAG, "persist failed"); return false; }
    ESP_LOGI(TAG, "enrolled secret in slot %u (%u used)", idx, s_count);
    return true;
}

uint64_t auth_counter(void) {
    return s_counter;
}

// Reserve the counter forward in NVS once it catches up to the persisted floor.
static void commit_counter(void) {
    if (s_counter < s_counter_floor) return;
    // Saturate: near UINT64_MAX the reserve-ahead would wrap the floor to a tiny value, rewinding the
    // replay floor below what's been honoured — a reboot could then re-accept an already-used counter.
    s_counter_floor = (s_counter > UINT64_MAX - COUNTER_RESERVE) ? UINT64_MAX : s_counter + COUNTER_RESERVE;
    if (nvs_set_u64(s_nvs, KEY_CTR, s_counter_floor) != ESP_OK || nvs_commit(s_nvs) != ESP_OK) {
        ESP_LOGE(TAG, "counter persist failed");
    }
}

#define HMAC_SHA256 PSA_ALG_HMAC(PSA_ALG_SHA_256)
static int hmac_sha256(const uint8_t key[AUTH_SECRET_LEN],
                       const uint8_t *msg, size_t msg_len, uint8_t out[32]) {
    psa_key_attributes_t attr = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_usage_flags(&attr, PSA_KEY_USAGE_SIGN_MESSAGE);
    psa_set_key_algorithm(&attr, HMAC_SHA256);
    psa_set_key_type(&attr, PSA_KEY_TYPE_HMAC);
    psa_key_id_t id;
    if (psa_import_key(&attr, key, AUTH_SECRET_LEN, &id) != PSA_SUCCESS) return -1;
    size_t olen = 0;
    psa_status_t st = psa_mac_compute(id, HMAC_SHA256, msg, msg_len, out, 32, &olen);
    psa_destroy_key(id);
    return (st == PSA_SUCCESS && olen == 32) ? 0 : -1;
}

auth_result_t auth_check(const uint8_t *cmd, size_t cmd_len,
                         uint64_t counter, const uint8_t tag[AUTH_TAG_LEN]) {
    // Static, not on-stack: ~½ KB, and auth_check runs frames deep in NimBLE's ATT server on the 4 KB
    // host task. ATT callbacks are serialized on that task, so one shared scratch buffer is safe.
    static uint8_t msg[512 + 8];   // largest control write (an OTA data chunk) + the 8-byte counter
    if (cmd_len > sizeof msg - 8) return AUTH_BAD_SIG;
    memcpy(msg, cmd, cmd_len);
    for (size_t i = 0; i < 8; i++) msg[cmd_len + i] = (uint8_t)(counter >> (8 * i));   // LE

    bool sig_ok = false;
    for (uint8_t i = 0; i < s_count; i++) {           // try every secret, flat timing
        uint8_t mac[32];
        if (hmac_sha256(s_secrets[i], msg, cmd_len + 8, mac) == 0 &&
            const_time_eq(mac, tag, AUTH_TAG_LEN)) sig_ok = true;
    }
    if (!sig_ok) return AUTH_BAD_SIG;
    if (counter <= s_counter) return AUTH_REPLAY;
    s_counter = counter;
    commit_counter();
    return AUTH_OK;
}
