#include "tinytest.h"
#include "relay.h"
#include "pins.h"

extern uint64_t  g_stub_gpio_write_mask;
extern esp_err_t g_stub_gpio_set_level_err;

#define RELAY_PINS ((1ULL << BOARD_RELAY_0) | (1ULL << BOARD_RELAY_1) | (1ULL << BOARD_RELAY_2) | \
                    (1ULL << BOARD_RELAY_3) | (1ULL << BOARD_RELAY_4) | (1ULL << BOARD_RELAY_5))

static void reset_world(void) {
    g_stub_gpio_write_mask    = ~0ULL;   // start all-high so OFF writes are observable
    g_stub_gpio_set_level_err = ESP_OK;
}

static void test_init_drives_all_relays_off(void) {
    reset_world();
    TT_ASSERT_EQ(relay_init(), ESP_OK);
    TT_ASSERT_EQ(g_stub_gpio_write_mask & RELAY_PINS, 0);   // active-high OFF = level 0
}

static void test_init_propagates_gpio_error(void) {
    reset_world();
    g_stub_gpio_set_level_err = ESP_FAIL;
    TT_ASSERT_EQ(relay_init(), ESP_FAIL);
}

static void test_set_port_on_then_off(void) {
    reset_world();
    TT_ASSERT_EQ(relay_set(0, true), ESP_OK);
    TT_ASSERT(g_stub_gpio_write_mask & (1ULL << BOARD_RELAY_0));
    TT_ASSERT_EQ(relay_set(0, false), ESP_OK);
    TT_ASSERT_EQ(g_stub_gpio_write_mask & (1ULL << BOARD_RELAY_0), 0);
}

static void test_set_mask_applies_selected_ports(void) {
    reset_world();
    TT_ASSERT_EQ(relay_set_mask(port_mask_from_u32(0x05)), ESP_OK);   // ports 0 and 2
    TT_ASSERT(g_stub_gpio_write_mask & (1ULL << BOARD_RELAY_0));
    TT_ASSERT(g_stub_gpio_write_mask & (1ULL << BOARD_RELAY_2));
    TT_ASSERT_EQ(g_stub_gpio_write_mask & (1ULL << BOARD_RELAY_1), 0);
}

static void test_set_out_of_range_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(relay_set(RELAY_COUNT, true), ESP_ERR_INVALID_ARG);
}

static void test_set_mask_propagates_error(void) {
    reset_world();
    g_stub_gpio_set_level_err = ESP_FAIL;
    TT_ASSERT_EQ(relay_set_mask(port_mask_from_u32(0x01)), ESP_FAIL);
}

TT_MAIN(
    TT_RUN(test_init_drives_all_relays_off);
    TT_RUN(test_init_propagates_gpio_error);
    TT_RUN(test_set_port_on_then_off);
    TT_RUN(test_set_mask_applies_selected_ports);
    TT_RUN(test_set_out_of_range_rejected);
    TT_RUN(test_set_mask_propagates_error);
)
