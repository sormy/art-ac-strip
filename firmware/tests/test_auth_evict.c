// auth.c compiled with CONFIG_APP_AUTH_EVICT_OLDEST=1 (see CMakeLists): a full table
// rolls over the oldest secret instead of rejecting the enroll.
#include <string.h>

#include "tinytest.h"

#include "auth.h"
#include "psa/crypto.h"   // stub_hmac_fake

void nvs_stub_reset(void);

static void mk(uint8_t out[AUTH_SECRET_LEN], uint8_t seed) {
    for (int i = 0; i < AUTH_SECRET_LEN; i++) out[i] = (uint8_t)(seed + i);
}

// A monotonically-climbing counter so each accepted command clears the replay floor.
static uint64_t s_ctr;

static bool verifies(const uint8_t secret[AUTH_SECRET_LEN]) {
    const uint8_t cmd[1] = { 0x04 };
    uint8_t msg[1 + 8];
    msg[0] = cmd[0];
    uint64_t c = ++s_ctr;
    for (size_t i = 0; i < 8; i++) msg[1 + i] = (uint8_t)(c >> (8 * i));
    uint8_t full[32], tag[AUTH_TAG_LEN];
    stub_hmac_fake(secret, AUTH_SECRET_LEN, msg, sizeof msg, full);
    memcpy(tag, full, AUTH_TAG_LEN);
    return auth_check(NULL, msg, sizeof msg, c, tag) == AUTH_OK;
}

static void fill(void) {
    for (int i = 0; i < AUTH_MAX_SECRETS; i++) {
        uint8_t s[AUTH_SECRET_LEN];
        mk(s, (uint8_t)(i + 1));
        TT_ASSERT_EQ(auth_enroll(s), ESP_OK);
    }
}

static void test_full_table_evicts_oldest(void) {
    nvs_stub_reset();
    auth_init();
    fill();
    uint8_t extra[AUTH_SECRET_LEN];
    mk(extra, 200);
    TT_ASSERT_EQ(auth_enroll(extra), ESP_OK);                 // never rejected in evict mode

    uint8_t oldest[AUTH_SECRET_LEN], second[AUTH_SECRET_LEN];
    mk(oldest, 1);
    mk(second, 2);
    TT_ASSERT(!verifies(oldest));                  // first-enrolled was overwritten
    TT_ASSERT(verifies(second));                   // the rest survive
    TT_ASSERT(verifies(extra));                    // newcomer is in
}

static void test_eviction_rolls_in_order(void) {
    nvs_stub_reset();
    auth_init();
    fill();
    for (int i = 0; i < AUTH_MAX_SECRETS; i++) {   // enroll a whole fresh set
        uint8_t e[AUTH_SECRET_LEN];
        mk(e, (uint8_t)(150 + i));
        TT_ASSERT_EQ(auth_enroll(e), ESP_OK);
    }
    for (int i = 0; i < AUTH_MAX_SECRETS; i++) {   // every original gone, every newcomer present
        uint8_t o[AUTH_SECRET_LEN], e[AUTH_SECRET_LEN];
        mk(o, (uint8_t)(i + 1));
        mk(e, (uint8_t)(150 + i));
        TT_ASSERT(!verifies(o));
        TT_ASSERT(verifies(e));
    }
}

static void test_reenroll_when_full_evicts_nobody(void) {
    nvs_stub_reset();
    auth_init();
    fill();
    uint8_t first[AUTH_SECRET_LEN];
    mk(first, 1);
    TT_ASSERT_EQ(auth_enroll(first), ESP_OK);                 // dedup: a known secret is a no-op even when full
    for (int i = 0; i < AUTH_MAX_SECRETS; i++) {   // nothing evicted
        uint8_t s[AUTH_SECRET_LEN];
        mk(s, (uint8_t)(i + 1));
        TT_ASSERT(verifies(s));
    }
}

TT_MAIN(
    TT_RUN(test_full_table_evicts_oldest);
    TT_RUN(test_eviction_rolls_in_order);
    TT_RUN(test_reenroll_when_full_evicts_nobody);
)
