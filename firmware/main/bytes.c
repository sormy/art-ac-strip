#include "bytes.h"

#include <string.h>

#define HEX_DIGIT_BITS 4
#define HEX_LETTER_BASE 10

bool bytes_equal_ct(const uint8_t *a, const uint8_t *b, size_t len) {
    uint8_t diff = 0;
    for (size_t i = 0; i < len; i++) diff |= (uint8_t)(a[i] ^ b[i]);
    return diff == 0;
}

static int hex_value(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + HEX_LETTER_BASE;
    if (c >= 'A' && c <= 'F') return c - 'A' + HEX_LETTER_BASE;
    return -1;
}

bool bytes_from_hex(const char *s, uint8_t *out, size_t len) {
    if (strlen(s) != 2 * len) return false;
    for (size_t i = 0; i < len; i++) {
        int hi = hex_value(s[2 * i]), lo = hex_value(s[2 * i + 1]);
        if (hi < 0 || lo < 0) return false;
        out[i] = (uint8_t)(hi << HEX_DIGIT_BITS | lo);
    }
    return true;
}
