#include "ble_proto.h"

ble_proto_decode_err_t ble_proto_decode_ports_cmd(
    const uint8_t *buf, size_t len, ble_proto_ports_cmd_t *out) {
    if (len != BLE_PROTO_PORTS_CMD_LEN) return BLE_PROTO_DECODE_BAD_LENGTH;
    uint8_t op    = buf[0];
    uint8_t arg   = buf[1];
    uint8_t value = buf[2];
    switch (op) {
    case BLE_PROTO_PORT_OP_SET_MASK:
        if (value & (uint8_t)~PORTS_MASK_ALL) return BLE_PROTO_DECODE_BAD_VALUE;
        break;
    case BLE_PROTO_PORT_OP_SET_PORT:
        if (arg >= PORTS_COUNT) return BLE_PROTO_DECODE_BAD_PORT;
        if (value > 1)          return BLE_PROTO_DECODE_BAD_VALUE;
        break;
    case BLE_PROTO_PORT_OP_TOGGLE:
        if (arg >= PORTS_COUNT) return BLE_PROTO_DECODE_BAD_PORT;
        break;
    case BLE_PROTO_PORT_OP_ALL_ON:
    case BLE_PROTO_PORT_OP_ALL_OFF:
        break;
    default:
        return BLE_PROTO_DECODE_BAD_OP;
    }
    out->op    = (ble_proto_port_op_t)op;
    out->arg   = arg;
    out->value = value;
    return BLE_PROTO_DECODE_OK;
}

size_t ble_proto_encode_status(uint8_t out[BLE_PROTO_STATUS_LEN], uint8_t mask) {
    out[0] = mask & PORTS_MASK_ALL;
    return BLE_PROTO_STATUS_LEN;
}

// Byte 0 is the system policy (fixed position so growing PORTS_COUNT can't shift it); bytes 1.. are
// the per-port policies.
size_t ble_proto_encode_defaults(uint8_t out[BLE_PROTO_DEFAULTS_LEN],
                                 const port_default_t in[PORTS_COUNT], port_default_t system) {
    out[0] = (uint8_t)system;
    for (uint8_t i = 0; i < PORTS_COUNT; i++) out[i + 1] = (uint8_t)in[i];
    return BLE_PROTO_DEFAULTS_LEN;
}

ble_proto_decode_err_t ble_proto_decode_defaults(
    const uint8_t *buf, size_t len, port_default_t out[PORTS_COUNT], port_default_t *out_system) {
    if (len != BLE_PROTO_DEFAULTS_LEN) return BLE_PROTO_DECODE_BAD_LENGTH;
    if (buf[0] > PORT_DEFAULT_LAST_STATE) return BLE_PROTO_DECODE_BAD_VALUE;   // system: off/on/last
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        if (buf[i + 1] > PORT_DEFAULT_SYSTEM) return BLE_PROTO_DECODE_BAD_VALUE;   // per-port: off/on/last/system
    }
    *out_system = (port_default_t)buf[0];
    for (uint8_t i = 0; i < PORTS_COUNT; i++) out[i] = (port_default_t)buf[i + 1];
    return BLE_PROTO_DECODE_OK;
}
