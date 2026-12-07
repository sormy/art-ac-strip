#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <psa/crypto.h>

#include "auth.h"
#include "rest.h"

// How a LAN write is signed (docs/WIFI.md): two headers carry the counter and
// hex(HMAC-SHA256(wifi_key, METHOD \n path \n counter \n payload)[:16]), where wifi_key is
// HMAC-SHA256(secret, REST_AUTH_KEY_LABEL) and the payload is the body, or for an OTA upload the image's
// SHA-256, declared up front in a third header.

#define REST_AUTH_KEY_LABEL        "art-ac-strip wifi"
#define REST_AUTH_COUNTER_HEADER   "X-Strip-Counter"
#define REST_AUTH_SIGNATURE_HEADER "X-Strip-Signature"
#define REST_AUTH_DIGEST_HEADER    "X-Strip-Image-Digest"
#define REST_AUTH_COUNTER_DIGITS   20   // UINT64_MAX
#define REST_AUTH_METHOD_MAX       6    // DELETE
#define REST_AUTH_PATH_MAX         64   // every route fits; a longer path can't be signed
#define REST_AUTH_PREFIX_MAX       (REST_AUTH_METHOD_MAX + REST_AUTH_PATH_MAX + REST_AUTH_COUNTER_DIGITS + 3)
#define REST_AUTH_IMAGE_DIGEST     32   // SHA-256

typedef struct {
    uint64_t             counter;
    uint8_t              tag[AUTH_TAG_LEN];
    size_t               prefix_len;
    uint8_t              prefix[REST_AUTH_PREFIX_MAX + 1];   // METHOD \n path \n counter \n, nul
    psa_hash_operation_t image;                              // OTA only, from image_start to image_matches
} rest_auth_t;

// The headers of a write (NULL when absent). false when either is missing or malformed, or the path is
// too long: the counter is canonical decimal, the signature exactly 32 hex digits.
bool rest_auth_parse(const char *method, const char *path, const char *counter, const char *signature,
                     rest_auth_t *out);

// Check the signature over prefix ‖ payload; payload up to REST_BODY_MAX.
auth_result_t rest_auth_verify(const rest_auth_t *a, const uint8_t *payload, size_t len);

// An OTA upload signs the digest it declares, verified before flashing; the image streamed after must
// hash to it: start, feed every chunk, then match. abort drops the hash of an upload that didn't finish.
bool rest_auth_image_start(rest_auth_t *a);
bool rest_auth_image_update(rest_auth_t *a, const uint8_t *chunk, size_t len);
bool rest_auth_image_matches(rest_auth_t *a, const uint8_t declared[REST_AUTH_IMAGE_DIGEST]);
void rest_auth_image_abort(rest_auth_t *a);
