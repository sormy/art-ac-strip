#include "ble_proto.h"

#include <string.h>

ble_proto_decode_err_t ble_proto_decode_ports_cmd(
    const uint8_t *buf, size_t len, ble_proto_ports_cmd_t *out) {
    if (len != BLE_PROTO_PORTS_CMD_LEN) return BLE_PROTO_DECODE_BAD_LENGTH;
    uint8_t op = buf[0];
    out->arg   = 0;
    out->value = 0;
    switch (op) {
    case BLE_PROTO_OP_ALL_MASK: {
        uint16_t mask = (uint16_t)(buf[1] | (buf[2] << 8));   // mask_lo ‖ mask_hi
        if (mask & (uint16_t)~PORTS_MASK_ALL) return BLE_PROTO_DECODE_BAD_VALUE;
        out->value = mask;
        break;
    }
    case BLE_PROTO_OP_PORT_ON:
    case BLE_PROTO_OP_PORT_OFF:
    case BLE_PROTO_OP_PORT_TOGGLE:
        if (buf[1] >= PORTS_COUNT) return BLE_PROTO_DECODE_BAD_PORT;
        out->arg = buf[1];
        break;
    case BLE_PROTO_OP_ALL_ON:
    case BLE_PROTO_OP_ALL_OFF:
        break;
    default:
        return BLE_PROTO_DECODE_BAD_OP;
    }
    out->op = (ble_proto_port_op_t)op;
    return BLE_PROTO_DECODE_OK;
}

size_t ble_proto_encode_info(uint8_t out[BLE_PROTO_INFO_LEN]) {
    out[0] = BLE_PROTO_VERSION;
    out[1] = PORTS_COUNT;
    return BLE_PROTO_INFO_LEN;
}

size_t ble_proto_encode_status(uint8_t out[BLE_PROTO_STATUS_LEN], uint16_t mask) {
    mask &= PORTS_MASK_ALL;
    for (size_t i = 0; i < BLE_PROTO_STATUS_LEN; i++) out[i] = (uint8_t)(mask >> (8u * i));
    return BLE_PROTO_STATUS_LEN;
}

// Byte 0 is the system policy (fixed position); bytes 1.. pack the per-port policies 2 bits each,
// LSB-first (port p → byte 1 + p/4, bits (p%4)*2). Padding bits in the last byte stay zero.
size_t ble_proto_encode_policy(uint8_t out[BLE_PROTO_POLICY_LEN],
                               const port_power_on_policy_t in[PORTS_COUNT],
                               port_power_on_policy_t system) {
    memset(out, 0, BLE_PROTO_POLICY_LEN);
    out[0] = (uint8_t)system;
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        out[1 + i / 4] |= (uint8_t)(((uint8_t)in[i] & 0x3u) << ((i % 4) * 2));
    }
    return BLE_PROTO_POLICY_LEN;
}

ble_proto_decode_err_t ble_proto_decode_policy(
    const uint8_t *buf, size_t len,
    port_power_on_policy_t out[PORTS_COUNT], port_power_on_policy_t *out_system) {
    if (len != BLE_PROTO_POLICY_LEN) return BLE_PROTO_DECODE_BAD_LENGTH;
    if (buf[0] > PORT_POLICY_LAST_STATE) return BLE_PROTO_DECODE_BAD_VALUE;   // system: off/on/last
    *out_system = (port_power_on_policy_t)buf[0];
    // Every 2-bit field is 0..3 — already a valid port_power_on_policy_t, so no per-port check.
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        out[i] = (port_power_on_policy_t)((buf[1 + i / 4] >> ((i % 4) * 2)) & 0x3u);
    }
    return BLE_PROTO_DECODE_OK;
}
