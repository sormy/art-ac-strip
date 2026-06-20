#include "esp_random.h"
#include "psa/crypto.h"

#include <string.h>

// esp_fill_random: a counter, so successive nonces differ (real RNG would too).
static uint8_t s_rng;
void esp_fill_random(void *buf, size_t len) {
    uint8_t *p = buf;
    for (size_t i = 0; i < len; i++) p[i] = s_rng++;
}

// Not HMAC — just deterministic in (key, msg). Good enough to exercise match logic.
void stub_hmac_fake(const uint8_t *key, size_t klen, const uint8_t *msg, size_t mlen, uint8_t out[32]) {
    for (size_t i = 0; i < 32; i++) {
        out[i] = (uint8_t)(key[i % klen] ^ msg[i % mlen] ^ (uint8_t)i);
    }
}

static uint8_t s_key[64];
static size_t  s_key_len;

psa_status_t psa_crypto_init(void) { return PSA_SUCCESS; }

psa_status_t psa_import_key(const psa_key_attributes_t *attr, const uint8_t *data, size_t len,
                            psa_key_id_t *id) {
    (void)attr;
    memcpy(s_key, data, len);
    s_key_len = len;
    *id = 1;
    return PSA_SUCCESS;
}

psa_status_t psa_mac_compute(psa_key_id_t id, psa_algorithm_t alg, const uint8_t *input, size_t ilen,
                             uint8_t *mac, size_t mac_size, size_t *mac_len) {
    (void)id; (void)alg;
    if (mac_size < 32) return -1;
    stub_hmac_fake(s_key, s_key_len, input, ilen, mac);
    *mac_len = 32;
    return PSA_SUCCESS;
}

psa_status_t psa_destroy_key(psa_key_id_t id) { (void)id; s_key_len = 0; return PSA_SUCCESS; }
