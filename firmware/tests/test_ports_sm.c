#include "tinytest.h"
#include "ports_sm.h"

#define M(v)  port_mask_from_u32((uint32_t)(v))   // build a mask from a small int
static uint32_t U(port_mask_t m) { return port_mask_lo32(&m); }   // read a mask as a small int

static void test_reset_clears_mask(void) {
    ports_sm_t s; ports_sm_set_mask(&s, M(0x15)); ports_sm_reset(&s);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0);
}

static void test_set_port_sets_and_clears(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_set_port(&s, 2, true), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x04);
    TT_ASSERT_EQ(ports_sm_set_port(&s, 2, false), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x00);
}

static void test_set_port_out_of_range_rejected(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_set_port(&s, PORTS_COUNT, true), PORTS_SM_ERR_PORT_RANGE);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0);
}

static void test_toggle_flips_bit(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_toggle(&s, 0), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x01);
    TT_ASSERT_EQ(ports_sm_toggle(&s, 0), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x00);
}

static void test_toggle_out_of_range_rejected(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_toggle(&s, 9), PORTS_SM_ERR_PORT_RANGE);
}

static void test_set_mask_accepts_in_range(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_set_mask(&s, M(0x3F)), PORTS_SM_OK);   // all 6 outlets
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x3F);
}

static void test_set_mask_rejects_high_bits(void) {
    ports_sm_t s; ports_sm_reset(&s);
    TT_ASSERT_EQ(ports_sm_set_mask(&s, M(0x40)), PORTS_SM_ERR_PORT_RANGE);   // bit 6 set
    TT_ASSERT_EQ(ports_sm_set_mask(&s, M(0xFF)), PORTS_SM_ERR_PORT_RANGE);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0);                                   // unchanged
}

static void test_all_on_all_off(void) {
    ports_sm_t s; ports_sm_reset(&s);
    ports_sm_all_on(&s);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0x3F);
    ports_sm_all_off(&s);
    TT_ASSERT_EQ(U(ports_sm_mask(&s)), 0);
}

static void test_resolve_off_is_all_zero(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = PORT_POLICY_OFF;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x3F), PORT_POLICY_OFF)), 0);
}

static void test_resolve_on_is_set_regardless_of_last(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = PORT_POLICY_ON;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x00), PORT_POLICY_OFF)), 0x3F);
}

static void test_resolve_last_state_uses_mask(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = PORT_POLICY_LAST_STATE;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x2A), PORT_POLICY_OFF)), 0x2A);
}

static void test_resolve_mixed_policies(void) {
    port_power_on_policy_t b[PORTS_COUNT] = {
        PORT_POLICY_ON, PORT_POLICY_OFF, PORT_POLICY_LAST_STATE,
        PORT_POLICY_LAST_STATE, PORT_POLICY_OFF, PORT_POLICY_ON };
    // last_state: ports 2 on, 3 off → bit2 from LAST, bit3 clear; bits 0,5 ON; rest off.
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x04), PORT_POLICY_OFF)), 0x25);   // 0b100101
}

static void test_resolve_invalid_policy_is_off(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = (port_power_on_policy_t)99;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x3F), PORT_POLICY_OFF)), 0);
}

static void test_resolve_system_follows_policy(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = PORT_POLICY_INHERIT;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x00), PORT_POLICY_ON)), 0x3F);    // system=ON
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x00), PORT_POLICY_OFF)), 0);      // system=OFF
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x05), PORT_POLICY_LAST_STATE)), 0x05);   // system=LAST
}

static void test_resolve_system_pointing_to_system_is_off(void) {
    port_power_on_policy_t b[PORTS_COUNT];
    for (int i = 0; i < PORTS_COUNT; i++) b[i] = PORT_POLICY_INHERIT;
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x3F), PORT_POLICY_INHERIT)), 0);   // defensive: no recursion
}

static void test_resolve_per_port_overrides_system(void) {
    port_power_on_policy_t b[PORTS_COUNT] = {
        PORT_POLICY_OFF, PORT_POLICY_INHERIT, PORT_POLICY_ON,
        PORT_POLICY_INHERIT, PORT_POLICY_INHERIT, PORT_POLICY_OFF };
    // system=ON → ports 1,3,4 on (system); port 2 on (explicit); ports 0,5 off.
    TT_ASSERT_EQ(U(ports_sm_resolve_startup(b, M(0x00), PORT_POLICY_ON)), 0x1E);   // 0b011110
}

static void test_any_last_state(void) {
    port_power_on_policy_t b[PORTS_COUNT] = {
        PORT_POLICY_OFF, PORT_POLICY_ON, PORT_POLICY_INHERIT,
        PORT_POLICY_OFF, PORT_POLICY_ON, PORT_POLICY_OFF };
    TT_ASSERT(!ports_sm_any_last_state(b, PORT_POLICY_OFF));                 // none, system off
    TT_ASSERT(ports_sm_any_last_state(b, PORT_POLICY_LAST_STATE));           // SYSTEM port inherits LAST
    b[3] = PORT_POLICY_LAST_STATE;
    TT_ASSERT(ports_sm_any_last_state(b, PORT_POLICY_OFF));                  // explicit LAST
}

TT_MAIN(
    TT_RUN(test_reset_clears_mask);
    TT_RUN(test_any_last_state);
    TT_RUN(test_set_port_sets_and_clears);
    TT_RUN(test_set_port_out_of_range_rejected);
    TT_RUN(test_toggle_flips_bit);
    TT_RUN(test_toggle_out_of_range_rejected);
    TT_RUN(test_set_mask_accepts_in_range);
    TT_RUN(test_set_mask_rejects_high_bits);
    TT_RUN(test_all_on_all_off);
    TT_RUN(test_resolve_off_is_all_zero);
    TT_RUN(test_resolve_on_is_set_regardless_of_last);
    TT_RUN(test_resolve_last_state_uses_mask);
    TT_RUN(test_resolve_mixed_policies);
    TT_RUN(test_resolve_invalid_policy_is_off);
    TT_RUN(test_resolve_system_follows_policy);
    TT_RUN(test_resolve_system_pointing_to_system_is_off);
    TT_RUN(test_resolve_per_port_overrides_system);
)
