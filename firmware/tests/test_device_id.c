#include <string.h>
#include "tinytest.h"
#include "device_id.h"

extern uint8_t   g_stub_mac[6];
extern esp_err_t g_stub_read_mac_err;

static void test_format_uses_lower_three_bytes(void) {
    char out[DEVICE_ID_LEN];
    uint8_t mac[6] = {0xAA, 0xBB, 0xCC, 0x12, 0x34, 0x56};
    device_id_format(mac, out);
    TT_ASSERT(strcmp(out, "art-ac-strip-123456") == 0);
}

static void test_format_preserves_leading_zeros(void) {
    char out[DEVICE_ID_LEN];
    uint8_t mac[6] = {0xAA, 0xBB, 0xCC, 0x00, 0x01, 0x02};
    device_id_format(mac, out);
    TT_ASSERT(strcmp(out, "art-ac-strip-000102") == 0);
}

static void test_format_emits_lowercase_hex(void) {
    char out[DEVICE_ID_LEN];
    uint8_t mac[6] = {0xDE, 0xAD, 0xBE, 0xEF, 0x00, 0xFF};
    device_id_format(mac, out);
    TT_ASSERT(strcmp(out, "art-ac-strip-ef00ff") == 0);
}

static void test_init_reads_mac_and_caches_name(void) {
    uint8_t mac[6] = {0x24, 0x6F, 0x28, 0xF4, 0xDC, 0x42};
    memcpy(g_stub_mac, mac, 6);
    g_stub_read_mac_err = ESP_OK;
    TT_ASSERT_EQ(device_id_init(), ESP_OK);
    TT_ASSERT(strcmp(device_id_get(), "art-ac-strip-f4dc42") == 0);
}

static void test_init_propagates_mac_read_error(void) {
    g_stub_read_mac_err = ESP_FAIL;
    TT_ASSERT_EQ(device_id_init(), ESP_FAIL);
}

TT_MAIN(
    TT_RUN(test_format_uses_lower_three_bytes);
    TT_RUN(test_format_preserves_leading_zeros);
    TT_RUN(test_format_emits_lowercase_hex);
    TT_RUN(test_init_reads_mac_and_caches_name);
    TT_RUN(test_init_propagates_mac_read_error);
)
