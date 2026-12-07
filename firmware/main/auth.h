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
} auth_result_t;

// Load enrolled secrets + replay counter from NVS. Call once at boot.
esp_err_t auth_init(void);

// Remember a client secret. Idempotent — re-enrolling is a no-op (like re-bonding).
// false if the table is full.
bool auth_enroll(const uint8_t secret[AUTH_SECRET_LEN]);

// Highest counter the strip has honoured — clients read this to resync to `+ 1`.
uint64_t auth_counter(void);

// Verify a signed command: tag == HMAC-SHA256(secret, cmd ‖ counter_le64)[:AUTH_TAG_LEN] for some
// enrolled secret, and counter strictly above the last honoured. On AUTH_OK the counter is committed.
auth_result_t auth_check(const uint8_t *cmd, size_t cmd_len,
                         uint64_t counter, const uint8_t tag[AUTH_TAG_LEN]);
