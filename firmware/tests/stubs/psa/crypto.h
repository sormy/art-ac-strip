#pragma once

// Host stub of the slice of PSA crypto that auth.c uses. The "HMAC" is a fake
// (stub_hmac_fake) — enough to test auth.c's table/match logic, not real crypto.

#include <stddef.h>
#include <stdint.h>

typedef int      psa_status_t;
typedef uint32_t psa_key_id_t;
typedef uint32_t psa_algorithm_t;
typedef uint16_t psa_key_type_t;
typedef uint32_t psa_key_usage_t;

#define PSA_SUCCESS                0
#define PSA_ALG_SHA_256            0x02000009u
#define PSA_ALG_HMAC(hash)         (0x03800000u | ((hash) & 0x000000ffu))
#define PSA_KEY_TYPE_HMAC          0x1100u
#define PSA_KEY_USAGE_SIGN_MESSAGE 0x0400u

typedef struct {
    uint8_t key[64];
    size_t  key_len;
} psa_key_attributes_t;
#define PSA_KEY_ATTRIBUTES_INIT { {0}, 0 }

static inline void psa_set_key_usage_flags(psa_key_attributes_t *a, psa_key_usage_t u) { (void)a; (void)u; }
static inline void psa_set_key_algorithm(psa_key_attributes_t *a, psa_algorithm_t alg) { (void)a; (void)alg; }
static inline void psa_set_key_type(psa_key_attributes_t *a, psa_key_type_t t)         { (void)a; (void)t; }

psa_status_t psa_crypto_init(void);
psa_status_t psa_import_key(const psa_key_attributes_t *attr, const uint8_t *data, size_t len,
                            psa_key_id_t *id);
psa_status_t psa_mac_compute(psa_key_id_t id, psa_algorithm_t alg, const uint8_t *input, size_t ilen,
                             uint8_t *mac, size_t mac_size, size_t *mac_len);
psa_status_t psa_destroy_key(psa_key_id_t id);

// Streaming hash: a fake SHA-256 (stub_sha256_fake), deterministic in the bytes and their order.
typedef struct {
    uint8_t h[32];
    size_t  pos;
} psa_hash_operation_t;
static inline psa_hash_operation_t psa_hash_operation_init(void) { return (psa_hash_operation_t){ {0}, 0 }; }
psa_status_t psa_hash_setup(psa_hash_operation_t *op, psa_algorithm_t alg);
psa_status_t psa_hash_update(psa_hash_operation_t *op, const uint8_t *input, size_t len);
psa_status_t psa_hash_finish(psa_hash_operation_t *op, uint8_t *hash, size_t size, size_t *len);
psa_status_t psa_hash_abort(psa_hash_operation_t *op);
void         stub_sha256_fake(const uint8_t *msg, size_t len, uint8_t out[32]);
extern psa_status_t g_stub_psa_hash_err;   // returned by setup/update/finish when set
extern int          g_stub_psa_hash_aborts;

// Deterministic stand-in for HMAC-SHA256, exposed so tests build the expected tag the same way.
void stub_hmac_fake(const uint8_t *key, size_t klen, const uint8_t *msg, size_t mlen, uint8_t out[32]);
