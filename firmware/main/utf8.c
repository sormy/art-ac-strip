#include "utf8.h"

#define ASCII_SPACE       0x20
#define ASCII_DEL         0x7F
#define C1_END            0xA0
#define UTF8_CONT_MASK    0xC0
#define UTF8_CONT         0x80
#define UTF8_PAYLOAD_MASK 0x3F
#define UTF8_PAYLOAD_BITS 6
#define UTF8_LEAD2_MIN    0xC2   // 0xC0/0xC1 only start overlong forms
#define UTF8_LEAD2_MAX    0xDF
#define UTF8_LEAD3_MIN    0xE0
#define UTF8_LEAD3_MAX    0xEF
#define UTF8_LEAD4_MIN    0xF0
#define UTF8_LEAD4_MAX    0xF4   // beyond it, past U+10FFFF
#define SURROGATE_MIN     0xD800
#define SURROGATE_MAX     0xDFFF
#define UNICODE_MAX       0x10FFFF

// Unicode 16.0's Cf (format) characters: invisible, so two strings that look alike could differ.
static const struct { uint32_t first, last; } FORMAT_CHARS[] = {
    {0xAD, 0xAD}, {0x600, 0x605}, {0x61C, 0x61C}, {0x6DD, 0x6DD}, {0x70F, 0x70F}, {0x890, 0x891},
    {0x8E2, 0x8E2}, {0x180E, 0x180E}, {0x200B, 0x200F}, {0x202A, 0x202E}, {0x2060, 0x2064},
    {0x2066, 0x206F}, {0xFEFF, 0xFEFF}, {0xFFF9, 0xFFFB}, {0x110BD, 0x110BD}, {0x110CD, 0x110CD},
    {0x13430, 0x1343F}, {0x1BCA0, 0x1BCA3}, {0x1D173, 0x1D17A}, {0xE0001, 0xE0001}, {0xE0020, 0xE007F},
};

static bool is_format_char(uint32_t cp) {
    for (size_t i = 0; i < sizeof FORMAT_CHARS / sizeof FORMAT_CHARS[0]; i++)
        if (cp >= FORMAT_CHARS[i].first && cp <= FORMAT_CHARS[i].last) return true;
    return false;
}

bool utf8_is_printable(const uint8_t *s, size_t len) {
    for (size_t i = 0; i < len;) {
        uint8_t c = s[i];
        size_t extra = c < UTF8_CONT ? 0 : c >= UTF8_LEAD2_MIN && c <= UTF8_LEAD2_MAX ? 1
                     : c >= UTF8_LEAD3_MIN && c <= UTF8_LEAD3_MAX ? 2
                     : c >= UTF8_LEAD4_MIN && c <= UTF8_LEAD4_MAX ? 3 : SIZE_MAX;
        if (extra == SIZE_MAX || len - i <= extra) return false;
        uint32_t cp = extra == 0 ? c : c & (UTF8_PAYLOAD_MASK >> extra);
        for (size_t k = 1; k <= extra; k++) {
            if ((s[i + k] & UTF8_CONT_MASK) != UTF8_CONT) return false;
            cp = (cp << UTF8_PAYLOAD_BITS) | (s[i + k] & UTF8_PAYLOAD_MASK);
        }
        static const uint32_t SHORTEST[] = { 0, 0x80, 0x800, 0x10000 };
        if (cp < SHORTEST[extra] || (cp >= SURROGATE_MIN && cp <= SURROGATE_MAX) || cp > UNICODE_MAX) return false;
        if (cp < ASCII_SPACE || (cp >= ASCII_DEL && cp < C1_END) || is_format_char(cp)) return false;
        i += extra + 1;
    }
    return true;
}
