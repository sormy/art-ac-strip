#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <esp_err.h>

#define AUTH_SECRET_LEN  32
#define AUTH_TAG_LEN     16   // truncated HMAC-SHA256
#define AUTH_COUNTER_LEN 8    // u64, little-endian on BLE
#define AUTH_MAX_SECRETS 6    // table size; the no-bond analogue of the bond table

typedef enum {
    AUTH_OK = 0,
    AUTH_BAD_SIG,    // tag matches no enrolled secret
    AUTH_REPLAY,     // valid tag, but counter not above the last honoured
    AUTH_STORAGE,    // valid, but the counter couldn't be persisted: refused, nothing committed
} auth_result_t;

// Load enrolled secrets + replay counter from NVS. Call once at boot.
esp_err_t auth_init(void);

// Remember a client secret. Idempotent — re-enrolling is a no-op (like re-bonding).
// ESP_ERR_NO_MEM when the table is full (and eviction is off); an NVS error leaves the table as it was.
esp_err_t auth_enroll(const uint8_t secret[AUTH_SECRET_LEN]);

// Highest counter the strip has honoured — clients read this to resync to `+ 1`.
uint64_t auth_counter(void);

// Verify a signed message from any transport: tag == HMAC-SHA256(key, msg)[:AUTH_TAG_LEN] for some
// enrolled secret, and `counter` (which msg encodes, in the transport's own form) strictly above the
// last honoured. key is the secret itself when key_label is NULL, else HMAC-SHA256(secret, key_label):
// a transport with its own label can't have its messages verified as another's. One counter serves
// every transport. On AUTH_OK the counter is committed. Safe from any task.
auth_result_t auth_check(const char *key_label, const uint8_t *msg, size_t msg_len, uint64_t counter,
                         const uint8_t tag[AUTH_TAG_LEN]);
