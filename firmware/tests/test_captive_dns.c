#include <string.h>

#include "captive_dns.h"
#include "freertos/task.h"
#include "tinytest.h"

#define AP_IP 0x0104a8c0u   // 192.168.4.1, network byte order

// "captive.apple.com", A, IN; id 0xbeef, recursion desired.
static const uint8_t QUERY_A[] = {
    0xbe, 0xef, 0x01, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    7, 'c', 'a', 'p', 't', 'i', 'v', 'e', 5, 'a', 'p', 'p', 'l', 'e', 3, 'c', 'o', 'm', 0,
    0x00, 0x01, 0x00, 0x01,
};
#define QUESTION_END sizeof QUERY_A

static size_t reply_to(const uint8_t *query, size_t len, uint8_t *out, size_t cap) {
    return captive_dns_reply(query, len, AP_IP, out, cap);
}

static void test_a_query_answered_with_our_address(void) {
    uint8_t out[CAPTIVE_DNS_MAX];
    size_t n = reply_to(QUERY_A, sizeof QUERY_A, out, sizeof out);
    TT_ASSERT_EQ(n, QUESTION_END + 16);
    TT_ASSERT_EQ(out[0], 0xbe);
    TT_ASSERT_EQ(out[1], 0xef);
    TT_ASSERT_EQ(out[2], 0x85);   // response, authoritative, recursion desired echoed
    TT_ASSERT_EQ(out[3], 0x00);   // NOERROR
    TT_ASSERT_EQ(out[5], 1);      // one question
    TT_ASSERT_EQ(out[7], 1);      // one answer
    TT_ASSERT_EQ(memcmp(&out[12], &QUERY_A[12], QUESTION_END - 12), 0);
    const uint8_t answer[] = { 0xc0, 0x0c, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4, 192, 168, 4, 1 };
    TT_ASSERT_EQ(memcmp(&out[QUESTION_END], answer, sizeof answer), 0);
}

static void test_other_types_get_an_empty_answer(void) {
    uint8_t query[sizeof QUERY_A], out[CAPTIVE_DNS_MAX];
    memcpy(query, QUERY_A, sizeof query);
    query[QUESTION_END - 3] = 28;   // AAAA
    size_t n = reply_to(query, sizeof query, out, sizeof out);
    TT_ASSERT_EQ(n, QUESTION_END);
    TT_ASSERT_EQ(out[3], 0x00);
    TT_ASSERT_EQ(out[7], 0);
}

static void test_trailing_records_dropped(void) {
    uint8_t query[sizeof QUERY_A + 11], out[CAPTIVE_DNS_MAX];
    memcpy(query, QUERY_A, sizeof QUERY_A);
    memset(&query[sizeof QUERY_A], 0, 11);   // an EDNS OPT record
    query[11] = 1;                           // ARCOUNT
    size_t n = reply_to(query, sizeof query, out, sizeof out);
    TT_ASSERT_EQ(n, QUESTION_END + 16);
    TT_ASSERT_EQ(out[11], 0);
}

typedef struct {
    const char *what;
    size_t      at;
    uint8_t     value;
    size_t      len;
} bad_case_t;

static void test_malformed_or_non_queries_dropped(void) {
    bad_case_t cases[] = {
        { "a response",         2, 0x81, sizeof QUERY_A },
        { "not a QUERY opcode", 2, 0x28, sizeof QUERY_A },
        { "two questions",      5, 2,    sizeof QUERY_A },
        { "no question",        5, 0,    sizeof QUERY_A },
        { "a name pointer",     12, 0xc0, sizeof QUERY_A },
        { "header only",        0, 0xbe, 11 },
        { "name runs off",      0, 0xbe, 20 },
        { "type cut short",     0, 0xbe, sizeof QUERY_A - 1 },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        uint8_t query[sizeof QUERY_A], out[CAPTIVE_DNS_MAX];
        memcpy(query, QUERY_A, sizeof query);
        query[cases[i].at] = cases[i].value;
        size_t n = reply_to(query, cases[i].len, out, sizeof out);
        if (n != 0) fprintf(stderr, "  answered %s\n", cases[i].what);
        TT_ASSERT_EQ(n, 0);
    }
}

static void test_reply_that_wont_fit_dropped(void) {
    uint8_t out[CAPTIVE_DNS_MAX];
    TT_ASSERT_EQ(reply_to(QUERY_A, sizeof QUERY_A, out, QUESTION_END + 15), 0);
    TT_ASSERT_EQ(reply_to(QUERY_A, sizeof QUERY_A, out, QUESTION_END + 16), QUESTION_END + 16);
}

static void test_start_and_stop(void) {
    TT_ASSERT_EQ(captive_dns_start("not an address"), ESP_ERR_INVALID_ARG);
    g_stub_xtaskcreate_fail = 1;
    TT_ASSERT_EQ(captive_dns_start("192.168.4.1"), ESP_ERR_NO_MEM);
    g_stub_xtaskcreate_fail = 0;
    TT_ASSERT_EQ(captive_dns_start("192.168.4.1"), ESP_OK);
    TT_ASSERT_EQ(captive_dns_start("192.168.4.1"), ESP_OK);   // already serving
    captive_dns_stop();
    captive_dns_stop();
}

TT_MAIN(
    TT_RUN(test_a_query_answered_with_our_address);
    TT_RUN(test_other_types_get_an_empty_answer);
    TT_RUN(test_trailing_records_dropped);
    TT_RUN(test_malformed_or_non_queries_dropped);
    TT_RUN(test_reply_that_wont_fit_dropped);
    TT_RUN(test_start_and_stop);
)
