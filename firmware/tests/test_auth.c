#include <string.h>

#include "tinytest.h"

#include "auth.h"
#include "psa/crypto.h"   // stub_hmac_fake — build the expected tag the same way the stub does

void nvs_stub_reset(void);

static const uint8_t CMD[3] = { 0x02, 0x03, 0x01 };   // a representative control command

static void make_secret(uint8_t out[AUTH_SECRET_LEN], uint8_t seed) {
    for (int i = 0; i < AUTH_SECRET_LEN; i++) out[i] = (uint8_t)(seed + i);
}

// Sign exactly as the firmware does: HMAC over cmd ‖ counter(LE64), truncated to AUTH_TAG_LEN.
static void sign(const uint8_t secret[AUTH_SECRET_LEN], const uint8_t *cmd, size_t clen,
                 uint64_t counter, uint8_t out[AUTH_TAG_LEN]) {
    uint8_t msg[64];
    memcpy(msg, cmd, clen);
    for (size_t i = 0; i < 8; i++) msg[clen + i] = (uint8_t)(counter >> (8 * i));
    uint8_t full[32];
    stub_hmac_fake(secret, AUTH_SECRET_LEN, msg, clen + 8, full);
    memcpy(out, full, AUTH_TAG_LEN);
}

// Frame as BLE does: the signed bytes are cmd ‖ counter(LE64).
static auth_result_t check(const uint8_t *cmd, size_t clen, uint64_t counter, const uint8_t tag[AUTH_TAG_LEN]) {
    uint8_t msg[64];
    memcpy(msg, cmd, clen);
    for (size_t i = 0; i < 8; i++) msg[clen + i] = (uint8_t)(counter >> (8 * i));
    return auth_check(NULL, msg, clen + 8, counter, tag);
}

static void test_enroll_then_check_ok(void) {
    nvs_stub_reset();
    TT_ASSERT_EQ(auth_init(), ESP_OK);
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 1);
    TT_ASSERT_EQ(auth_enroll(secret), ESP_OK);

    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 1, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_OK);
}

static void test_check_rejects_wrong_tag(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 1);
    auth_enroll(secret);

    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 1, tag);
    tag[0] ^= 0xFF;                                   // one flipped byte → no match
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_BAD_SIG);
}

static void test_check_rejects_unenrolled_secret(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t enrolled[AUTH_SECRET_LEN], stranger[AUTH_SECRET_LEN];
    make_secret(enrolled, 1);
    make_secret(stranger, 99);
    auth_enroll(enrolled);

    uint8_t tag[AUTH_TAG_LEN];
    sign(stranger, CMD, sizeof CMD, 1, tag);          // valid tag, but for a secret we never stored
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_BAD_SIG);
}

static void test_check_matches_any_enrolled(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t a[AUTH_SECRET_LEN], b[AUTH_SECRET_LEN];
    make_secret(a, 1);
    make_secret(b, 50);
    auth_enroll(a);
    auth_enroll(b);

    uint8_t tag[AUTH_TAG_LEN];
    sign(b, CMD, sizeof CMD, 1, tag);                 // second-enrolled secret still authenticates
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_OK);
}

static void test_tag_covers_command_and_counter(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 1);
    auth_enroll(secret);

    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 5, tag);            // tag bound to counter 5
    uint8_t other[3] = { 0x05, 0x00, 0x00 };
    TT_ASSERT_EQ(check(other, sizeof other, 5, tag), AUTH_BAD_SIG);   // different command
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 6, tag), AUTH_BAD_SIG);       // different counter
}

static void test_counter_must_climb(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 1);
    auth_enroll(secret);

    uint8_t t1[AUTH_TAG_LEN], t2[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 10, t1);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 10, t1), AUTH_OK);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 10, t1), AUTH_REPLAY);   // same counter → replay
    sign(secret, CMD, sizeof CMD, 9, t2);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 9, t2), AUTH_REPLAY);    // lower counter → replay
    TT_ASSERT_EQ(auth_counter(), 10u);
}

static void test_reenroll_is_dedup_noop(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t a[AUTH_SECRET_LEN];
    make_secret(a, 7);
    for (int i = 0; i < AUTH_SECRET_LEN; i++) TT_ASSERT_EQ(auth_enroll(a), ESP_OK);   // 32× the same secret

    for (int s = 1; s <= 5; s++) {
        uint8_t other[AUTH_SECRET_LEN];
        make_secret(other, (uint8_t)(100 + s));
        TT_ASSERT_EQ(auth_enroll(other), ESP_OK);               // five more distinct still fit (table holds 6)
    }
}

static void test_table_full_rejects(void) {
    nvs_stub_reset();
    auth_init();
    for (int s = 0; s < 6; s++) {
        uint8_t secret[AUTH_SECRET_LEN];
        make_secret(secret, (uint8_t)(10 + s));
        TT_ASSERT_EQ(auth_enroll(secret), ESP_OK);
    }
    uint8_t overflow[AUTH_SECRET_LEN];
    make_secret(overflow, 200);
    TT_ASSERT_EQ(auth_enroll(overflow), ESP_ERR_NO_MEM);               // seventh distinct secret → rejected
}

static void test_secrets_persist_across_reinit(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 3);
    auth_enroll(secret);

    TT_ASSERT_EQ(auth_init(), ESP_OK);               // "reboot": reload from NVS
    uint8_t tag[AUTH_TAG_LEN];
    uint64_t c = auth_counter() + 1;
    sign(secret, CMD, sizeof CMD, c, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, c, tag), AUTH_OK);
}

static void test_counter_resumes_ahead_after_reinit(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 4);
    auth_enroll(secret);
    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 3, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 3, tag), AUTH_OK);

    TT_ASSERT_EQ(auth_init(), ESP_OK);               // reboot: floor was reserved ahead of 3
    TT_ASSERT(auth_counter() >= 3u);                 // never rewinds below what was honoured
    uint64_t floor = auth_counter();
    sign(secret, CMD, sizeof CMD, floor, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, floor, tag), AUTH_REPLAY);   // must exceed the floor
}

static void test_counter_reserve_saturates_near_max(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 4);
    auth_enroll(secret);

    uint64_t high = UINT64_MAX - 5;                  // reserve-ahead would wrap without the saturate
    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, high, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, high, tag), AUTH_OK);

    TT_ASSERT_EQ(auth_init(), ESP_OK);               // reboot: the floor must not have wrapped down
    TT_ASSERT(auth_counter() >= high);               // never rewinds below what was honoured
    sign(secret, CMD, sizeof CMD, high, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, high, tag), AUTH_REPLAY);   // old counter still rejected
}

static void test_no_secrets_check_bad_sig(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t tag[AUTH_TAG_LEN] = {0};
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_BAD_SIG);   // empty table authenticates nobody
}

extern int g_stub_nvs_set_blob_err;

static void test_failed_enroll_leaves_table_as_it_was(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 7);
    g_stub_nvs_set_blob_err = ESP_FAIL;
    TT_ASSERT_EQ(auth_enroll(secret), ESP_FAIL);
    g_stub_nvs_set_blob_err = 0;
    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 1, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_BAD_SIG);   // not enrolled in RAM either
}

#define LABEL "wifi"
static const uint8_t WIFI_MSG[] = "PUT\n/v1/ports/0\n5\n{\"on\":true}";

static void sign_labelled(const uint8_t secret[AUTH_SECRET_LEN], uint8_t full[32]) {
    uint8_t key[AUTH_SECRET_LEN];
    stub_hmac_fake(secret, AUTH_SECRET_LEN, (const uint8_t *)LABEL, strlen(LABEL), key);
    stub_hmac_fake(key, AUTH_SECRET_LEN, WIFI_MSG, sizeof WIFI_MSG - 1, full);
}

static void test_any_framing_one_counter(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 8);
    auth_enroll(secret);
    uint8_t full[32];
    sign_labelled(secret, full);
    TT_ASSERT_EQ(auth_check(LABEL, WIFI_MSG, sizeof WIFI_MSG - 1, 5, full), AUTH_OK);
    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 5, tag);
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 5, tag), AUTH_REPLAY);   // counter 5 is spent, whatever the framing
}

static void test_label_separates_transports(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 9);
    auth_enroll(secret);
    uint8_t labelled[32], raw[32];
    sign_labelled(secret, labelled);
    stub_hmac_fake(secret, AUTH_SECRET_LEN, WIFI_MSG, sizeof WIFI_MSG - 1, raw);
    TT_ASSERT_EQ(auth_check(NULL, WIFI_MSG, sizeof WIFI_MSG - 1, 5, labelled), AUTH_BAD_SIG);
    TT_ASSERT_EQ(auth_check(LABEL, WIFI_MSG, sizeof WIFI_MSG - 1, 5, raw), AUTH_BAD_SIG);
}

extern int g_stub_nvs_set_u64_err;

static void test_counter_persist_failure_refuses_and_rolls_back(void) {
    nvs_stub_reset();
    auth_init();
    uint8_t secret[AUTH_SECRET_LEN];
    make_secret(secret, 10);
    auth_enroll(secret);
    uint8_t tag[AUTH_TAG_LEN];
    sign(secret, CMD, sizeof CMD, 1, tag);
    g_stub_nvs_set_u64_err = ESP_FAIL;
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_STORAGE);
    TT_ASSERT_EQ(auth_counter(), 0u);                            // nothing committed
    g_stub_nvs_set_u64_err = 0;
    TT_ASSERT_EQ(check(CMD, sizeof CMD, 1, tag), AUTH_OK);       // the same command goes through once it can
    TT_ASSERT_EQ(auth_init(), ESP_OK);
    TT_ASSERT(auth_counter() >= 1u);                             // and the reserve did land
}

TT_MAIN(
    TT_RUN(test_failed_enroll_leaves_table_as_it_was);
    TT_RUN(test_any_framing_one_counter);
    TT_RUN(test_label_separates_transports);
    TT_RUN(test_counter_persist_failure_refuses_and_rolls_back);
    TT_RUN(test_enroll_then_check_ok);
    TT_RUN(test_check_rejects_wrong_tag);
    TT_RUN(test_check_rejects_unenrolled_secret);
    TT_RUN(test_check_matches_any_enrolled);
    TT_RUN(test_tag_covers_command_and_counter);
    TT_RUN(test_counter_must_climb);
    TT_RUN(test_reenroll_is_dedup_noop);
    TT_RUN(test_table_full_rejects);
    TT_RUN(test_secrets_persist_across_reinit);
    TT_RUN(test_counter_resumes_ahead_after_reinit);
    TT_RUN(test_counter_reserve_saturates_near_max);
    TT_RUN(test_no_secrets_check_bad_sig);
)
