#pragma once

#include <stddef.h>
#include <stdint.h>

#include "ports_sm.h"   // port_default_t, PORTS_COUNT, PORTS_MASK_ALL

// Mirrored from NimBLE so this module stays NimBLE-free (host-testable).
#define BLE_PROTO_ATT_INVALID_LEN  0x0D
#define BLE_PROTO_ATT_REJECTED     0xFC

#define BLE_PROTO_STATUS_LEN     1u
#define BLE_PROTO_PORTS_CMD_LEN  3u
#define BLE_PROTO_DEFAULTS_LEN   (PORTS_COUNT + 1u)   // 6 per-port policies + 1 system policy

typedef enum {
    BLE_PROTO_PORT_OP_SET_MASK = 0x01,   // value = 6-bit mask;  arg ignored
    BLE_PROTO_PORT_OP_SET_PORT = 0x02,   // arg = port; value = 0/1
    BLE_PROTO_PORT_OP_TOGGLE   = 0x03,   // arg = port; value ignored
    BLE_PROTO_PORT_OP_ALL_ON   = 0x04,
    BLE_PROTO_PORT_OP_ALL_OFF  = 0x05,
} ble_proto_port_op_t;

typedef enum {
    BLE_PROTO_DECODE_OK = 0,
    BLE_PROTO_DECODE_BAD_LENGTH,
    BLE_PROTO_DECODE_BAD_OP,
    BLE_PROTO_DECODE_BAD_PORT,
    BLE_PROTO_DECODE_BAD_VALUE,
} ble_proto_decode_err_t;

typedef struct {
    ble_proto_port_op_t op;
    uint8_t arg;
    uint8_t value;
} ble_proto_ports_cmd_t;

ble_proto_decode_err_t ble_proto_decode_ports_cmd(
    const uint8_t *buf, size_t len, ble_proto_ports_cmd_t *out);

size_t ble_proto_encode_status(uint8_t out[BLE_PROTO_STATUS_LEN], uint8_t mask);

size_t ble_proto_encode_defaults(uint8_t out[BLE_PROTO_DEFAULTS_LEN],
                                 const port_default_t in[PORTS_COUNT], port_default_t system);
ble_proto_decode_err_t ble_proto_decode_defaults(
    const uint8_t *buf, size_t len, port_default_t out[PORTS_COUNT], port_default_t *out_system);
