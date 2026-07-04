#include <string.h>
#include "tinytest.h"
#include "ble_proto.h"

// The command frame is 1 + ceil(N/8) bytes; the test strip is N=6 → 2-byte frame (op + 1 arg byte).
static uint32_t U(port_mask_t m) { return port_mask_lo32(&m); }

static void test_decode_bad_length(void) {
    // Length is per-op: ALL_MASK = 1+ceil(N/8) (2 at N=6), PORT_* = 2, ALL_ON/OFF = 1.
    ble_proto_ports_cmd_t c;
    uint8_t buf[4] = {0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 0, &c), BLE_PROTO_DECODE_BAD_LENGTH);   // empty
    uint8_t mask[4] = {BLE_PROTO_OP_ALL_MASK, 0, 0, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(mask, 1, &c), BLE_PROTO_DECODE_BAD_LENGTH);  // ALL_MASK wants 2
    uint8_t port[4] = {BLE_PROTO_OP_PORT_ON, 0, 0, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(port, 1, &c), BLE_PROTO_DECODE_BAD_LENGTH);  // PORT_* wants 2
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(port, 3, &c), BLE_PROTO_DECODE_BAD_LENGTH);
    uint8_t all[4] = {BLE_PROTO_OP_ALL_ON, 0, 0, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(all, 2, &c), BLE_PROTO_DECODE_BAD_LENGTH);   // ALL_ON wants 1
}

static void test_decode_bad_op(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[2] = {0x00, 0};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_BAD_OP);
    buf[0] = 0x07;   // past ALL_OFF (0x06)
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_BAD_OP);
}

static void test_decode_all_mask(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[2] = {BLE_PROTO_OP_ALL_MASK, 0x2A};   // ceil(N/8)=1 mask byte
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_OP_ALL_MASK);
    TT_ASSERT_EQ(U(c.value), 0x2A);
}

static void test_decode_all_mask_rejects_high_bits(void) {
    ble_proto_ports_cmd_t c;
    uint8_t b6[2] = {BLE_PROTO_OP_ALL_MASK, 0x40};   // bit 6 set (N=6)
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(b6, 2, &c), BLE_PROTO_DECODE_BAD_VALUE);
    uint8_t b7[2] = {BLE_PROTO_OP_ALL_MASK, 0x80};   // bit 7 set
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(b7, 2, &c), BLE_PROTO_DECODE_BAD_VALUE);
}

static void test_decode_port_on_off(void) {
    ble_proto_ports_cmd_t c;
    uint8_t on[2] = {BLE_PROTO_OP_PORT_ON, 4};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(on, 2, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_OP_PORT_ON);
    TT_ASSERT_EQ(c.arg, 4);
    uint8_t off[2] = {BLE_PROTO_OP_PORT_OFF, 5};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(off, 2, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_OP_PORT_OFF);
    TT_ASSERT_EQ(c.arg, 5);
}

static void test_decode_port_bad_port(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, PORTS_COUNT};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_BAD_PORT);
}

static void test_decode_toggle(void) {
    ble_proto_ports_cmd_t c;
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_TOGGLE, 5};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.arg, 5);
    buf[1] = PORTS_COUNT;
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(buf, 2, &c), BLE_PROTO_DECODE_BAD_PORT);
}

static void test_decode_all_on_off(void) {
    ble_proto_ports_cmd_t c;
    uint8_t on[1]  = {BLE_PROTO_OP_ALL_ON};    // op only
    uint8_t off[1] = {BLE_PROTO_OP_ALL_OFF};
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(on,  1, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_OP_ALL_ON);
    TT_ASSERT_EQ(ble_proto_decode_ports_cmd(off, 1, &c), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(c.op, BLE_PROTO_OP_ALL_OFF);
}

static void test_encode_info(void) {
    uint8_t out[BLE_PROTO_INFO_LEN];
    TT_ASSERT_EQ(ble_proto_encode_info(out), BLE_PROTO_INFO_LEN);
    TT_ASSERT_EQ(out[0], BLE_PROTO_VERSION);   // contract version
    TT_ASSERT_EQ(out[1], PORTS_COUNT);         // port count
}

static void test_encode_status_writes_ceil_n8_bytes(void) {
    uint8_t out[BLE_PROTO_STATUS_LEN];
    TT_ASSERT_EQ(ble_proto_encode_status(out, port_mask_full()), BLE_PROTO_STATUS_LEN);   // 1 byte at N=6
    TT_ASSERT_EQ(out[0], 0x3F);   // all 6 outlets on
}

static void test_encode_policy_roundtrips_and_packs(void) {
    port_power_on_policy_t in[PORTS_COUNT] = {
        PORT_POLICY_ON, PORT_POLICY_OFF, PORT_POLICY_LAST_STATE,
        PORT_POLICY_INHERIT, PORT_POLICY_ON, PORT_POLICY_INHERIT };
    uint8_t buf[BLE_PROTO_POLICY_LEN];
    TT_ASSERT_EQ(ble_proto_encode_policy(buf, in, PORT_POLICY_LAST_STATE), BLE_PROTO_POLICY_LEN);
    TT_ASSERT_EQ(buf[0], PORT_POLICY_LAST_STATE);   // byte 0 = system policy
    TT_ASSERT_EQ(buf[1], 0xE1);   // ports 0..3: 01,00,10,11 packed LSB-first
    TT_ASSERT_EQ(buf[2], 0x0D);   // ports 4..5: 01,11 (padding bits zero)
    port_power_on_policy_t out[PORTS_COUNT]; port_power_on_policy_t sys;
    TT_ASSERT_EQ(ble_proto_decode_policy(buf, BLE_PROTO_POLICY_LEN, out, &sys), BLE_PROTO_DECODE_OK);
    TT_ASSERT(memcmp(in, out, sizeof in) == 0);
    TT_ASSERT_EQ(sys, PORT_POLICY_LAST_STATE);
}

static void test_decode_policy_bad_length(void) {
    port_power_on_policy_t out[PORTS_COUNT]; port_power_on_policy_t sys;
    uint8_t buf[BLE_PROTO_POLICY_LEN] = {0};
    TT_ASSERT_EQ(ble_proto_decode_policy(buf, BLE_PROTO_POLICY_LEN - 1, out, &sys),
                 BLE_PROTO_DECODE_BAD_LENGTH);
}

static void test_decode_policy_bad_system_value(void) {
    port_power_on_policy_t out[PORTS_COUNT]; port_power_on_policy_t sys;
    uint8_t buf[BLE_PROTO_POLICY_LEN] = {0};
    buf[0] = PORT_POLICY_INHERIT;   // byte 0 = Inherit (3) is invalid for the system policy
    TT_ASSERT_EQ(ble_proto_decode_policy(buf, BLE_PROTO_POLICY_LEN, out, &sys),
                 BLE_PROTO_DECODE_BAD_VALUE);
}

static void test_decode_policy_ignores_padding_bits(void) {
    port_power_on_policy_t out[PORTS_COUNT]; port_power_on_policy_t sys;
    uint8_t buf[BLE_PROTO_POLICY_LEN] = {0};
    buf[0] = PORT_POLICY_OFF;
    buf[2] = 0xFD;   // ports 4,5 = 01,11; padding bits 4..7 must be ignored (N=6)
    TT_ASSERT_EQ(ble_proto_decode_policy(buf, BLE_PROTO_POLICY_LEN, out, &sys), BLE_PROTO_DECODE_OK);
    TT_ASSERT_EQ(out[4], PORT_POLICY_ON);
    TT_ASSERT_EQ(out[5], PORT_POLICY_INHERIT);
}

TT_MAIN(
    TT_RUN(test_decode_bad_length);
    TT_RUN(test_decode_bad_op);
    TT_RUN(test_decode_all_mask);
    TT_RUN(test_decode_all_mask_rejects_high_bits);
    TT_RUN(test_decode_port_on_off);
    TT_RUN(test_decode_port_bad_port);
    TT_RUN(test_decode_toggle);
    TT_RUN(test_decode_all_on_off);
    TT_RUN(test_encode_info);
    TT_RUN(test_encode_status_writes_ceil_n8_bytes);
    TT_RUN(test_encode_policy_roundtrips_and_packs);
    TT_RUN(test_decode_policy_bad_length);
    TT_RUN(test_decode_policy_bad_system_value);
    TT_RUN(test_decode_policy_ignores_padding_bits);
)
