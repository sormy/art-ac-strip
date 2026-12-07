#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define BYTE_BITS 8

static inline uint32_t bytes_get_le32(const uint8_t *p) {
    uint32_t v = 0;
    for (size_t i = 0; i < sizeof v; i++) v |= (uint32_t)p[i] << (BYTE_BITS * i);
    return v;
}

static inline uint64_t bytes_get_le64(const uint8_t *p) {
    uint64_t v = 0;
    for (size_t i = 0; i < sizeof v; i++) v |= (uint64_t)p[i] << (BYTE_BITS * i);
    return v;
}

static inline void bytes_put_le64(uint8_t *p, uint64_t v) {
    for (size_t i = 0; i < sizeof v; i++) p[i] = (uint8_t)(v >> (BYTE_BITS * i));
}

// Compares every byte, so the time taken doesn't reveal where a secret first differs.
bool bytes_equal_ct(const uint8_t *a, const uint8_t *b, size_t len);

// Exactly 2*len hex digits, either case, into len bytes.
bool bytes_from_hex(const char *s, uint8_t *out, size_t len);
