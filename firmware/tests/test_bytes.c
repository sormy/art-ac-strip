#include <string.h>

#include "bytes.h"
#include "tinytest.h"

static void test_little_endian_round_trip(void) {
    const uint8_t wire[] = { 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x88 };
    TT_ASSERT_EQ(bytes_get_le32(wire), 0x04030201u);
    TT_ASSERT(bytes_get_le64(wire) == 0x8807060504030201ull);
    uint8_t out[sizeof wire];
    bytes_put_le64(out, 0x8807060504030201ull);
    TT_ASSERT(memcmp(out, wire, sizeof wire) == 0);
}

static void test_equal_ct(void) {
    const uint8_t a[] = { 1, 2, 3 }, b[] = { 1, 2, 3 }, c[] = { 1, 2, 4 };
    TT_ASSERT(bytes_equal_ct(a, b, sizeof a));
    TT_ASSERT(!bytes_equal_ct(a, c, sizeof a));
    TT_ASSERT(bytes_equal_ct(a, c, 0));
}

static void test_from_hex(void) {
    uint8_t out[3];
    TT_ASSERT(bytes_from_hex("0aFf10", out, sizeof out));
    TT_ASSERT(out[0] == 0x0A && out[1] == 0xFF && out[2] == 0x10);
    const char *bad[] = { "0aff1", "0aff100", "0aff1g", " aff10", "" };   // short, long, non-hex, space, empty
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) TT_ASSERT(!bytes_from_hex(bad[i], out, sizeof out));
}

TT_MAIN(
    TT_RUN(test_little_endian_round_trip);
    TT_RUN(test_equal_ct);
    TT_RUN(test_from_hex);
)
