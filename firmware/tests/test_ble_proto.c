#include <string.h>
#include "tinytest.h"
#include "ble_proto.h"

static void test_decode_bad_length(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_BAD_LENGTH);
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 4, &c), BLE_PROTO_DECODE_BAD_LENGTH);
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 0, &c), BLE_PROTO_DECODE_BAD_LENGTH);
}

static void test_decode_bad_op(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {0x00, 0, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_OP);
    buf[0] = 0x06;
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_OP);
}

static void test_decode_set_mask(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_SET_MASK, 0xFF, 0x2A};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_PORT_OP_SET_MASK);
    TT_ASSERT_EQ(c.value, 0x2A);
}

static void test_decode_set_mask_rejects_high_bits(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_SET_MASK, 0, 0x40};   // bit 6 set
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_VALUE);
}

static void test_decode_set_port(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_SET_PORT, 4, 1};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.arg, 4);
    TT_ASSERT_EQ(c.value, 1);
}

static void test_decode_set_port_bad_port(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_SET_PORT, PORTS_COUNT, 1};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_PORT);
}

static void test_decode_set_port_bad_value(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_SET_PORT, 0, 2};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_VALUE);
}

static void test_decode_toggle(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[3] = {BLE_PROTO_PORT_OP_TOGGLE, 5, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.arg, 5);
    buf[1] = PORTS_COUNT;
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 3, &c), BLE_PROTO_DECODE_BAD_PORT);
}

static void test_decode_all_on_off(void) {
    ble_proto_ports_cmd_t c;
    uint8_t on[3]  = {BLE_PROTO_PORT_OP_ALL_ON,  0, 0};
    uint8_t off[3] = {BLE_PROTO_PORT_OP_ALL_OFF, 0, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(on,  3, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_PORT_OP_ALL_ON);
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(off, 3, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_PORT_OP_ALL_OFF);
}

static void test_encode_status_masks_high_bits(void) {
    uint8_t out[1];
    TT_ASSERT_EQ(ble_proto_encode_status(out, 0xFF), 1);
    TT_ASSERT_EQ(out[0], PORTS_MASK_ALL);
}

static void test_encode_defaults_roundtrips(void) {
    port_default_t in[PORTS_COUNT] = {
        PORT_DEFAULT_ON, PORT_DEFAULT_OFF, PORT_DEFAULT_LAST_STATE,
        PORT_DEFAULT_SYSTEM, PORT_DEFAULT_ON, PORT_DEFAULT_SYSTEM };
    uint8_t buf[BLE_PROTO_DEFAULTS_LEN];
    TT_ASSERT_EQ(ble_proto_encode_defaults(buf, in, PORT_DEFAULT_LAST_STATE), BLE_PROTO_DEFAULTS_LEN);
    TT_ASSERT_EQ(buf[0], PORT_DEFAULT_LAST_STATE);   // byte 0 = system policy
    port_default_t out[PORTS_COUNT]; port_default_t sys;
    TT_ASSERT_EQ(ble_proto_decode_defaults(buf, BLE_PROTO_DEFAULTS_LEN, out, &sys), BLE_PROTO_DECODE_OK);
    TT_ASSERT(memcmp(in, out, sizeof in) == 0);
    TT_ASSERT_EQ(sys, PORT_DEFAULT_LAST_STATE);
}

static void test_decode_defaults_bad_length(void) {
    port_default_t out[PORTS_COUNT]; port_default_t sys;
    uint8_t buf[BLE_PROTO_DEFAULTS_LEN] = {0};
    TT_ASSERT_EQ(ble_proto_decode_defaults(buf, BLE_PROTO_DEFAULTS_LEN - 1, out, &sys),
                 BLE_PROTO_DECODE_BAD_LENGTH);
}

static void test_decode_defaults_bad_per_port_value(void) {
    port_default_t out[PORTS_COUNT]; port_default_t sys;
    uint8_t buf[BLE_PROTO_DEFAULTS_LEN] = {0, 1, 2, 3, 4, 0, 0};   // per-port byte = 4 invalid (> SYSTEM)
    TT_ASSERT_EQ(ble_proto_decode_defaults(buf, BLE_PROTO_DEFAULTS_LEN, out, &sys),
                 BLE_PROTO_DECODE_BAD_VALUE);
}

static void test_decode_defaults_bad_system_value(void) {
    port_default_t out[PORTS_COUNT]; port_default_t sys;
    uint8_t buf[BLE_PROTO_DEFAULTS_LEN] = {3, 1, 2, 0, 0, 0, 0};   // byte 0 = SYSTEM is invalid for system
    TT_ASSERT_EQ(ble_proto_decode_defaults(buf, BLE_PROTO_DEFAULTS_LEN, out, &sys),
                 BLE_PROTO_DECODE_BAD_VALUE);
}

TT_MAIN(
    TT_RUN(test_decode_bad_length);
    TT_RUN(test_decode_bad_op);
    TT_RUN(test_decode_set_mask);
    TT_RUN(test_decode_set_mask_rejects_high_bits);
    TT_RUN(test_decode_set_port);
    TT_RUN(test_decode_set_port_bad_port);
    TT_RUN(test_decode_set_port_bad_value);
    TT_RUN(test_decode_toggle);
    TT_RUN(test_decode_all_on_off);
    TT_RUN(test_encode_status_masks_high_bits);
    TT_RUN(test_encode_defaults_roundtrips);
    TT_RUN(test_decode_defaults_bad_length);
    TT_RUN(test_decode_defaults_bad_per_port_value);
    TT_RUN(test_decode_defaults_bad_system_value);
)
