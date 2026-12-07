#pragma once

#include <stddef.h>
#include <stdint.h>

#include "ports_sm.h"   // port_power_on_policy_t, PORTS_COUNT, PORTS_MASK_ALL

// Mirrored from NimBLE so this module stays NimBLE-free (host-testable).
#define BLE_PROTO_ATT_INVALID_LEN  0x0D
#define BLE_PROTO_ATT_UNLIKELY     0x0E
#define BLE_PROTO_ATT_REJECTED     0xFC
// A bad hmac tag is an application-layer refusal, not a link-security one: the ATT application-error
// range (0x80-0x9F) says "no" without the 0x05 INSUFFICIENT_AUTHEN that makes a central start pairing.
#define BLE_PROTO_ATT_AUTH_FAILED  0x80

#define BLE_PROTO_PORTS_MAX     255u                                // protocol ceiling: port_count is a u8
#define BLE_PROTO_ADV_STATUS_MAX 16u                                // advert carries status only up to here
                                                                    // (2 status bytes still fit the 31 B budget)
#define BLE_PROTO_VERSION       1u                                  // contract version (info byte 0)
#define BLE_PROTO_INFO_LEN      2u                                  // [version][port_count]
#define BLE_PROTO_STATUS_LEN    PORTS_MASK_BYTES                    // ceil(N/8) LE mask, no padding
// Ports command length is per-op: ALL_ON/OFF = 1 (op only), PORT_* = 2 (op + index),
// ALL_MASK = 1 + ceil(N/8) (op + mask). This is the widest, so it sizes the receive buffer.
#define BLE_PROTO_PORTS_CMD_MAX (1u + BLE_PROTO_STATUS_LEN)
#define BLE_PROTO_POLICY_PACKED (((unsigned)PORTS_COUNT + 3u) / 4u) // ceil(N/4), 2 bits/port
#define BLE_PROTO_POLICY_LEN    (1u + BLE_PROTO_POLICY_PACKED)      // [system_policy][packed per-port]

typedef enum {
    BLE_PROTO_OP_ALL_MASK    = 0x01,   // value = ceil(N/8)-byte LE port mask
    BLE_PROTO_OP_PORT_ON     = 0x02,   // arg = port
    BLE_PROTO_OP_PORT_OFF    = 0x03,   // arg = port
    BLE_PROTO_OP_PORT_TOGGLE = 0x04,   // arg = port
    BLE_PROTO_OP_ALL_ON      = 0x05,
    BLE_PROTO_OP_ALL_OFF     = 0x06,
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
    uint8_t     arg;    // PORT_ON/PORT_OFF/PORT_TOGGLE port index
    port_mask_t value;  // ALL_MASK: full port mask (the PORT_* ops carry only a port index)
} ble_proto_ports_cmd_t;

ble_proto_decode_err_t ble_proto_decode_ports_cmd(
    const uint8_t *buf, size_t len, ble_proto_ports_cmd_t *out);

size_t ble_proto_encode_info(uint8_t out[BLE_PROTO_INFO_LEN]);

size_t ble_proto_encode_status(uint8_t out[BLE_PROTO_STATUS_LEN], port_mask_t mask);

size_t ble_proto_encode_policy(uint8_t out[BLE_PROTO_POLICY_LEN],
                               const port_power_on_policy_t in[PORTS_COUNT],
                               port_power_on_policy_t system);
ble_proto_decode_err_t ble_proto_decode_policy(
    const uint8_t *buf, size_t len,
    port_power_on_policy_t out[PORTS_COUNT], port_power_on_policy_t *out_system);
