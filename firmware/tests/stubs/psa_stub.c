#include "esp_random.h"
#include "psa/crypto.h"

#include <string.h>

// esp_fill_random: a counter, so successive nonces differ (real RNG would too).
static uint8_t s_rng;
void esp_fill_random(void *buf, size_t len) {
    uint8_t *p = buf;
    for (size_t i = 0; i < len; i++) p[i] = s_rng++;
}

// Not HMAC — just deterministic in (key, msg), every byte of each reaching both tag halves.
void stub_hmac_fake(const uint8_t *key, size_t klen, const uint8_t *msg, size_t mlen, uint8_t out[32]) {
    for (size_t i = 0; i < 32; i++) out[i] = (uint8_t)(key[i % klen] ^ i);
    for (size_t j = 0; j < mlen; j++) {
        out[j % 16] ^= (uint8_t)(msg[j] + j);
        out[16 + j % 16] ^= (uint8_t)(msg[j] ^ j);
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

psa_status_t g_stub_psa_hash_err;
int          g_stub_psa_hash_aborts;

static void mix(psa_hash_operation_t *op, const uint8_t *in, size_t len) {
    for (size_t i = 0; i < len; i++, op->pos++) op->h[op->pos % 32] ^= (uint8_t)(in[i] + op->pos);
}

psa_status_t psa_hash_setup(psa_hash_operation_t *op, psa_algorithm_t alg) {
    (void)alg;
    *op = psa_hash_operation_init();
    return g_stub_psa_hash_err;
}

psa_status_t psa_hash_update(psa_hash_operation_t *op, const uint8_t *input, size_t len) {
    if (g_stub_psa_hash_err) return g_stub_psa_hash_err;
    mix(op, input, len);
    return PSA_SUCCESS;
}

psa_status_t psa_hash_finish(psa_hash_operation_t *op, uint8_t *hash, size_t size, size_t *len) {
    if (g_stub_psa_hash_err || size < 32) return g_stub_psa_hash_err ? g_stub_psa_hash_err : -1;
    memcpy(hash, op->h, 32);
    *len = 32;
    return PSA_SUCCESS;
}

psa_status_t psa_hash_abort(psa_hash_operation_t *op) {
    (void)op;
    g_stub_psa_hash_aborts++;
    return PSA_SUCCESS;
}

void stub_sha256_fake(const uint8_t *msg, size_t len, uint8_t out[32]) {
    psa_hash_operation_t op = psa_hash_operation_init();
    mix(&op, msg, len);
    memcpy(out, op.h, 32);
}
