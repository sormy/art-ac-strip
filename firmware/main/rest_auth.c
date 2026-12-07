#include "rest_auth.h"

#include <stdio.h>
#include <string.h>

#include "bytes.h"

#define DECIMAL_BASE 10

static bool parse_counter(const char *s, uint64_t *out) {
    size_t n = strlen(s);
    if (n == 0 || n > REST_AUTH_COUNTER_DIGITS || (s[0] == '0' && n > 1)) return false;
    uint64_t v = 0;
    for (size_t i = 0; i < n; i++) {
        if (s[i] < '0' || s[i] > '9') return false;
        uint64_t digit = (uint64_t)(s[i] - '0');
        if (v > (UINT64_MAX - digit) / DECIMAL_BASE) return false;
        v = v * DECIMAL_BASE + digit;
    }
    *out = v;
    return true;
}

bool rest_auth_parse(const char *method, const char *path, const char *counter, const char *signature,
                     rest_auth_t *out) {
    if (!method || !path || !counter || !signature) return false;
    if (strlen(method) > REST_AUTH_METHOD_MAX || strlen(path) > REST_AUTH_PATH_MAX) return false;
    if (!parse_counter(counter, &out->counter) || !bytes_from_hex(signature, out->tag, AUTH_TAG_LEN)) return false;
    int n = snprintf((char *)out->prefix, sizeof out->prefix, "%s\n%s\n%s\n", method, path, counter);
    out->prefix_len = (size_t)n;
    return true;
}

auth_result_t rest_auth_verify(const rest_auth_t *a, const uint8_t *payload, size_t len) {
    uint8_t msg[REST_AUTH_PREFIX_MAX + REST_BODY_MAX];
    if (len > REST_BODY_MAX) return AUTH_BAD_SIG;
    memcpy(msg, a->prefix, a->prefix_len);
    if (len) memcpy(msg + a->prefix_len, payload, len);
    return auth_check(REST_AUTH_KEY_LABEL, msg, a->prefix_len + len, a->counter, a->tag);
}

bool rest_auth_image_start(rest_auth_t *a) {
    a->image = psa_hash_operation_init();
    return psa_hash_setup(&a->image, PSA_ALG_SHA_256) == PSA_SUCCESS;
}

bool rest_auth_image_update(rest_auth_t *a, const uint8_t *chunk, size_t len) {
    return psa_hash_update(&a->image, chunk, len) == PSA_SUCCESS;
}

bool rest_auth_image_matches(rest_auth_t *a, const uint8_t declared[REST_AUTH_IMAGE_DIGEST]) {
    uint8_t digest[REST_AUTH_IMAGE_DIGEST];
    size_t len = 0;
    if (psa_hash_finish(&a->image, digest, sizeof digest, &len) != PSA_SUCCESS || len != sizeof digest) {
        psa_hash_abort(&a->image);
        return false;
    }
    return memcmp(digest, declared, sizeof digest) == 0;
}

void rest_auth_image_abort(rest_auth_t *a) { psa_hash_abort(&a->image); }
