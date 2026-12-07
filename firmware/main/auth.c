#include "auth.h"

#include <string.h>

#include <sdkconfig.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <nvs.h>
#include <psa/crypto.h>

#include "bytes.h"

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
static uint64_t     s_counter_floor; // highest floor reserved; may still be on its way to NVS
static uint64_t     s_floor_durable; // floor NVS holds: a counter below it is safe to honour at once
static uint32_t     s_generation;    // bumped by every table change, so a racing enroll retries
static nvs_handle_t s_nvs;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;   // the state above: BLE and HTTP tasks both call in
static SemaphoreHandle_t s_persist;   // orders floor writes so NVS only climbs; guards no state

typedef struct {
    uint8_t secrets[AUTH_MAX_SECRETS][AUTH_SECRET_LEN];
    uint8_t  count;
    uint8_t  next;
    uint32_t generation;
} table_t;

esp_err_t auth_init(void) {
    s_count = 0;
    s_next = 0;
    s_counter = 0;
    s_counter_floor = 0;
    s_floor_durable = 0;
    psa_crypto_init();   // idempotent; HMAC lives in PSA on mbedtls 4
    if (!s_persist) s_persist = xSemaphoreCreateMutex();
    if (!s_persist) return ESP_ERR_NO_MEM;
    esp_err_t err = nvs_open(NVS_NS, NVS_READWRITE, &s_nvs);
    if (err != ESP_OK) return err;
    size_t len = sizeof s_secrets;
    if (nvs_get_blob(s_nvs, KEY_BLOB, s_secrets, &len) == ESP_OK && len % AUTH_SECRET_LEN == 0) {
        s_count = (uint8_t)(len / AUTH_SECRET_LEN);
    }
    uint8_t next = 0;
    if (nvs_get_u8(s_nvs, KEY_NEXT, &next) == ESP_OK && next < AUTH_MAX_SECRETS) s_next = next;
    nvs_get_u64(s_nvs, KEY_CTR, &s_counter);   // absent → 0
    s_counter_floor = s_floor_durable = s_counter;   // already reserved ahead at last persist
    ESP_LOGI(TAG, "%u secret(s) enrolled, counter floor %llu", s_count, (unsigned long long)s_counter);
    return ESP_OK;
}

static void snapshot(table_t *t) {
    portENTER_CRITICAL(&s_mux);
    memcpy(t->secrets, s_secrets, sizeof s_secrets);
    t->count = s_count;
    t->next = s_next;
    t->generation = s_generation;
    portEXIT_CRITICAL(&s_mux);
}

// The new table goes live unless another enroll beat it there. false: retry from a fresh snapshot.
static bool commit(const table_t *t) {
    portENTER_CRITICAL(&s_mux);
    bool current = t->generation == s_generation;
    if (current) {
        memcpy(s_secrets, t->secrets, sizeof s_secrets);
        s_count = t->count;
        s_next = t->next;
        s_generation++;
    }
    portEXIT_CRITICAL(&s_mux);
    return current;
}

static bool has_secret(const table_t *t, const uint8_t secret[AUTH_SECRET_LEN]) {
    for (uint8_t i = 0; i < t->count; i++) {
        if (bytes_equal_ct(t->secrets[i], secret, AUTH_SECRET_LEN)) return true;
    }
    return false;
}

static esp_err_t persist(const table_t *t) {
    esp_err_t err = nvs_set_blob(s_nvs, KEY_BLOB, t->secrets, (size_t)t->count * AUTH_SECRET_LEN);
    if (err == ESP_OK) err = nvs_set_u8(s_nvs, KEY_NEXT, t->next);
    if (err == ESP_OK) err = nvs_commit(s_nvs);
    return err;
}

// One enroll attempt against a snapshot. ESP_ERR_INVALID_STATE: another enroll committed first.
static esp_err_t enroll_once(const uint8_t secret[AUTH_SECRET_LEN]) {
    table_t t;
    snapshot(&t);
    if (has_secret(&t, secret)) return ESP_OK;   // re-enroll = no-op, like re-bonding

    uint8_t idx;
    if (t.count < AUTH_MAX_SECRETS) {
        idx = t.count++;
    } else {
#if CONFIG_APP_AUTH_EVICT_OLDEST
        idx = t.next;                                 // rolling allow-list: overwrite the oldest
        t.next = (uint8_t)((t.next + 1) % AUTH_MAX_SECRETS);
        ESP_LOGW(TAG, "table full — evicting oldest secret in slot %u", idx);
#else
        ESP_LOGW(TAG, "enroll rejected: table full");
        return ESP_ERR_NO_MEM;
#endif
    }
    memcpy(t.secrets[idx], secret, AUTH_SECRET_LEN);
    esp_err_t err = persist(&t);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "enroll persist failed: %s", esp_err_to_name(err));
        table_t committed;
        snapshot(&committed);
        persist(&committed);   // best effort: a racing enroll's write may have landed in between
        return err;
    }
    if (!commit(&t)) return ESP_ERR_INVALID_STATE;
    ESP_LOGI(TAG, "enrolled secret in slot %u (%u used)", idx, t.count);
    return ESP_OK;
}

esp_err_t auth_enroll(const uint8_t secret[AUTH_SECRET_LEN]) {
    esp_err_t err;
    while ((err = enroll_once(secret)) == ESP_ERR_INVALID_STATE) {}   // the loser persists last, with both
    return err;
}

uint64_t auth_counter(void) {
    portENTER_CRITICAL(&s_mux);
    uint64_t c = s_counter;
    portEXIT_CRITICAL(&s_mux);
    return c;
}

// The next floor to reserve, saturating: near UINT64_MAX the reserve-ahead would wrap to a tiny value,
// rewinding the replay floor below what's been honoured.
static uint64_t reserve_ahead(uint64_t counter) {
    return counter > UINT64_MAX - COUNTER_RESERVE ? UINT64_MAX : counter + COUNTER_RESERVE;
}

#define HMAC_SHA256     PSA_ALG_HMAC(PSA_ALG_SHA_256)
#define HMAC_SHA256_LEN 32
_Static_assert(HMAC_SHA256_LEN == AUTH_SECRET_LEN, "a derived key is an HMAC digest");

static int hmac_sha256(const uint8_t key[AUTH_SECRET_LEN],
                       const uint8_t *msg, size_t msg_len, uint8_t out[HMAC_SHA256_LEN]) {
    psa_key_attributes_t attr = PSA_KEY_ATTRIBUTES_INIT;
    psa_set_key_usage_flags(&attr, PSA_KEY_USAGE_SIGN_MESSAGE);
    psa_set_key_algorithm(&attr, HMAC_SHA256);
    psa_set_key_type(&attr, PSA_KEY_TYPE_HMAC);
    psa_key_id_t id;
    if (psa_import_key(&attr, key, AUTH_SECRET_LEN, &id) != PSA_SUCCESS) return -1;
    size_t olen = 0;
    psa_status_t st = psa_mac_compute(id, HMAC_SHA256, msg, msg_len, out, HMAC_SHA256_LEN, &olen);
    psa_destroy_key(id);
    return (st == PSA_SUCCESS && olen == HMAC_SHA256_LEN) ? 0 : -1;
}

static bool signed_by(const uint8_t secret[AUTH_SECRET_LEN], const char *key_label,
                      const uint8_t *msg, size_t msg_len, const uint8_t tag[AUTH_TAG_LEN]) {
    uint8_t key[AUTH_SECRET_LEN], mac[HMAC_SHA256_LEN];
    if (!key_label) memcpy(key, secret, sizeof key);
    else if (hmac_sha256(secret, (const uint8_t *)key_label, strlen(key_label), key) != 0) return false;
    return hmac_sha256(key, msg, msg_len, mac) == 0 && bytes_equal_ct(mac, tag, AUTH_TAG_LEN);
}

static esp_err_t persist_floor(uint64_t floor) {
    esp_err_t err = nvs_set_u64(s_nvs, KEY_CTR, floor);
    return err == ESP_OK ? nvs_commit(s_nvs) : err;
}

// Makes the floor covering `counter` durable before it's honoured; on failure the accept is undone.
static auth_result_t persist_reserve(uint64_t counter, uint64_t prev_counter) {
    xSemaphoreTake(s_persist, portMAX_DELAY);
    portENTER_CRITICAL(&s_mux);
    if (counter >= s_counter_floor) s_counter_floor = reserve_ahead(counter);   // a failed writer rolled it back
    uint64_t floor = s_counter_floor;
    bool covered = counter < s_floor_durable;   // an earlier writer already saved a higher floor
    portEXIT_CRITICAL(&s_mux);
    esp_err_t err = covered ? ESP_OK : persist_floor(floor);
    portENTER_CRITICAL(&s_mux);
    if (err == ESP_OK && floor > s_floor_durable) s_floor_durable = floor;
    if (err != ESP_OK) {
        if (s_counter_floor == floor) s_counter_floor = s_floor_durable;
        if (s_counter == counter) s_counter = prev_counter;
    }
    portEXIT_CRITICAL(&s_mux);
    xSemaphoreGive(s_persist);
    if (err == ESP_OK) return AUTH_OK;
    ESP_LOGE(TAG, "counter persist failed: %s", esp_err_to_name(err));
    return AUTH_STORAGE;
}

auth_result_t auth_check(const char *key_label, const uint8_t *msg, size_t msg_len, uint64_t counter,
                         const uint8_t tag[AUTH_TAG_LEN]) {
    table_t t;
    snapshot(&t);
    bool sig_ok = false;
    for (uint8_t i = 0; i < t.count; i++) {           // try every secret, flat timing
        if (signed_by(t.secrets[i], key_label, msg, msg_len, tag)) sig_ok = true;
    }
    if (!sig_ok) return AUTH_BAD_SIG;

    portENTER_CRITICAL(&s_mux);
    if (counter <= s_counter) {
        portEXIT_CRITICAL(&s_mux);
        return AUTH_REPLAY;
    }
    uint64_t prev_counter = s_counter;
    s_counter = counter;
    bool durable = counter < s_floor_durable;
    if (!durable && counter >= s_counter_floor) s_counter_floor = reserve_ahead(counter);
    portEXIT_CRITICAL(&s_mux);

    return durable ? AUTH_OK : persist_reserve(counter, prev_counter);
}
