#include <string.h>

#include "tinytest.h"
#include "utf8.h"

static bool printable(const char *s) { return utf8_is_printable((const uint8_t *)s, strlen(s)); }

static void test_accepts_every_encoded_length(void) {
    TT_ASSERT(utf8_is_printable(NULL, 0));
    TT_ASSERT(printable("Grow lights ~"));
    TT_ASSERT(printable("Caf\xc3\xa9 \xe2\x98\x95 \xf0\x9f\x8c\xb1"));   // 2, 3, 4-byte forms
    TT_ASSERT(printable("\xc2\xa0\xef\xbf\xbd\xf4\x8f\xbf\xbf"));        // NBSP, U+FFFD, U+10FFFF
}

static void test_rejects_controls_and_format_chars(void) {
    const char *bad[] = {
        "tab\there", "nul\x01", "del\x7f", "c1\xc2\x80", "c1\xc2\x9f",                // C0, DEL, C1 edges
        "soft\xc2\xadhyphen", "zero\xe2\x80\x8bwidth", "bom\xef\xbb\xbf", "tag\xf3\xa0\x81\xbf",   // Cf: first, mid, BOM, last
    };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) TT_ASSERT(!printable(bad[i]));
}

static void test_rejects_malformed_encoding(void) {
    const char *bad[] = {
        "\xc3", "\xe2\x98", "\xc3\x28", "\x80",               // truncated, bad continuation, stray continuation
        "\xc0\xaf", "\xc1\xbf", "\xe0\x80\xaf", "\xf0\x80\x80\xaf",   // overlong 2, 3, 4-byte
        "\xed\xa0\x80", "\xed\xbf\xbf",                       // surrogates
        "\xf4\x90\x80\x80", "\xf5\x80\x80\x80", "\xff",       // past U+10FFFF, never valid
    };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) TT_ASSERT(!printable(bad[i]));
}

TT_MAIN(
    TT_RUN(test_accepts_every_encoded_length);
    TT_RUN(test_rejects_controls_and_format_chars);
    TT_RUN(test_rejects_malformed_encoding);
)
