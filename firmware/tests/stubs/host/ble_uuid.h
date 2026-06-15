#ifndef H_BLE_UUID_
#define H_BLE_UUID_

#include <stdint.h>

#define BLE_UUID_TYPE_16    16
#define BLE_UUID_TYPE_128   128

typedef struct { uint8_t type; } ble_uuid_t;
typedef struct { ble_uuid_t u; uint16_t value;     } ble_uuid16_t;
typedef struct { ble_uuid_t u; uint8_t  value[16]; } ble_uuid128_t;

#define BLE_UUID16_INIT(v)    { { BLE_UUID_TYPE_16 }, (v) }
#define BLE_UUID128_INIT(...) { { BLE_UUID_TYPE_128 }, { __VA_ARGS__ } }

#endif
