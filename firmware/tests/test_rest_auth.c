#include <string.h>

#include "psa/crypto.h"
#include "rest_auth.h"
#include "tinytest.h"

void nvs_stub_reset(void);

#define SIG "00112233445566778899aabbccddeeff"

typedef struct {
    const char *method, *path, *counter, *signature;
} parse_case_t;

static void test_parse_rejects(void) {
    char long_path[REST_AUTH_PATH_MAX + 2];
    memset(long_path, 'a', sizeof long_path - 1);
    long_path[sizeof long_path - 1] = '\0';
    const parse_case_t cases[] = {
        { "PUT", "/v1/ports", NULL, SIG },
        { "PUT", "/v1/ports", "1", NULL },
        { NULL, "/v1/ports", "1", SIG },                       // a method that can't be signed
        { "OPTIONS", "/v1/ports", "1", SIG },
        { "PUT", long_path, "1", SIG },
        { "PUT", "/v1/ports", "", SIG },
        { "PUT", "/v1/ports", "01", SIG },                      // not canonical
        { "PUT", "/v1/ports", "-1", SIG },
        { "PUT", "/v1/ports", "1x", SIG },
        { "PUT", "/v1/ports", "18446744073709551616", SIG },    // UINT64_MAX + 1
        { "PUT", "/v1/ports", "123456789012345678901", SIG },   // 21 digits
        { "PUT", "/v1/ports", "1", "00112233445566778899aabbccddee" },
        { "PUT", "/v1/ports", "1", "00112233445566778899aabbccddeeffaa" },
        { "PUT", "/v1/ports", "1", "zz112233445566778899aabbccddeeff" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        rest_auth_t a;
        TT_ASSERT(!rest_auth_parse(cases[i].method, cases[i].path, cases[i].counter, cases[i].signature, &a));
    }
}

static void test_parse_builds_the_prefix(void) {
    rest_auth_t a;
    TT_ASSERT(rest_auth_parse("DELETE", "/v1/wifi", "18446744073709551615", "00112233445566778899AABBCCDDEEFF", &a));
    TT_ASSERT_EQ(a.counter, UINT64_MAX);
    TT_ASSERT_EQ(a.tag[15], 0xff);
    const char expected[] = "DELETE\n/v1/wifi\n18446744073709551615\n";
    TT_ASSERT_EQ(a.prefix_len, sizeof expected - 1);
    TT_ASSERT(memcmp(a.prefix, expected, a.prefix_len) == 0);
    TT_ASSERT(rest_auth_parse("PUT", "/v1/ports", "0", SIG, &a));

    char longest_path[REST_AUTH_PATH_MAX + 1];
    memset(longest_path, 'a', REST_AUTH_PATH_MAX);
    longest_path[REST_AUTH_PATH_MAX] = '\0';
    TT_ASSERT(rest_auth_parse("DELETE", longest_path, "18446744073709551615", SIG, &a));
    TT_ASSERT_EQ(a.prefix_len, (size_t)REST_AUTH_PREFIX_MAX);
    TT_ASSERT_EQ(a.prefix[REST_AUTH_PREFIX_MAX - 1], '\n');   // the longest prefix keeps its last byte
}

static void test_verify_signs_prefix_and_payload(void) {
    nvs_stub_reset();
    TT_ASSERT_EQ(auth_init(), ESP_OK);
    uint8_t secret[AUTH_SECRET_LEN];
    memset(secret, 7, sizeof secret);
    TT_ASSERT_EQ(auth_enroll(secret), ESP_OK);
    const char msg[] = "PUT\n/v1/ports/0\n3\n{\"on\":true}";
    uint8_t key[AUTH_SECRET_LEN], mac[32];
    stub_hmac_fake(secret, AUTH_SECRET_LEN, (const uint8_t *)REST_AUTH_KEY_LABEL, strlen(REST_AUTH_KEY_LABEL), key);
    stub_hmac_fake(key, AUTH_SECRET_LEN, (const uint8_t *)msg, sizeof msg - 1, mac);
    char sig[2 * AUTH_TAG_LEN + 1];
    for (int i = 0; i < AUTH_TAG_LEN; i++) {
        static const char HEX[] = "0123456789abcdef";
        sig[2 * i] = HEX[mac[i] >> 4];
        sig[2 * i + 1] = HEX[mac[i] & 0xf];
    }
    sig[2 * AUTH_TAG_LEN] = '\0';
    rest_auth_t a;
    TT_ASSERT(rest_auth_parse("PUT", "/v1/ports/0", "3", sig, &a));
    uint8_t oversize[REST_BODY_MAX + 1] = { 0 };
    TT_ASSERT_EQ(rest_auth_verify(&a, oversize, sizeof oversize), AUTH_BAD_SIG);
    TT_ASSERT_EQ(rest_auth_verify(&a, (const uint8_t *)"{\"on\":true}", 11), AUTH_OK);
}

static void test_image_matches_its_digest(void) {
    rest_auth_t a;
    uint8_t digest[REST_AUTH_IMAGE_DIGEST];
    stub_sha256_fake((const uint8_t *)"x", 1, digest);
    TT_ASSERT(rest_auth_image_start(&a));
    TT_ASSERT(rest_auth_image_update(&a, (const uint8_t *)"x", 1));
    TT_ASSERT(rest_auth_image_matches(&a, digest));
    TT_ASSERT(rest_auth_image_start(&a));
    TT_ASSERT(rest_auth_image_update(&a, (const uint8_t *)"y", 1));
    TT_ASSERT(!rest_auth_image_matches(&a, digest));
}

static void test_image_digest_failure(void) {
    rest_auth_t a;
    uint8_t digest[REST_AUTH_IMAGE_DIGEST] = { 0 };
    TT_ASSERT(rest_auth_image_start(&a));
    TT_ASSERT(rest_auth_image_update(&a, (const uint8_t *)"x", 1));
    g_stub_psa_hash_err = -1;
    g_stub_psa_hash_aborts = 0;
    TT_ASSERT(!rest_auth_image_matches(&a, digest));
    TT_ASSERT_EQ(g_stub_psa_hash_aborts, 1);
    g_stub_psa_hash_err = PSA_SUCCESS;
}

TT_MAIN(
    TT_RUN(test_parse_rejects);
    TT_RUN(test_parse_builds_the_prefix);
    TT_RUN(test_verify_signs_prefix_and_payload);
    TT_RUN(test_image_matches_its_digest);
    TT_RUN(test_image_digest_failure);
)
