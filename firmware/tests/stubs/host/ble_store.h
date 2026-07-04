#ifndef H_BLE_STORE_
#define H_BLE_STORE_

#include "host/ble_hs.h"   // ble_addr_t

#define BLE_STORE_OBJ_TYPE_OUR_SEC   1
#define BLE_STORE_OBJ_TYPE_PEER_SEC  2
#define BLE_STORE_OBJ_TYPE_CCCD      3

#define BLE_STORE_OBJ_TYPE_CSFC      8

#define BLE_STORE_EVENT_OVERFLOW     1
#define BLE_STORE_EVENT_FULL         2

struct ble_store_value_sec  { ble_addr_t peer_addr; };
struct ble_store_value_cccd { ble_addr_t peer_addr; uint16_t chr_val_handle; uint16_t flags; unsigned value_changed:1; };
struct ble_store_value_csfc { ble_addr_t peer_addr; uint8_t csfc[2]; };
union  ble_store_value {
    struct ble_store_value_sec  sec;
    struct ble_store_value_cccd cccd;
    struct ble_store_value_csfc csfc;
};

struct ble_store_key_cccd { ble_addr_t peer_addr; uint16_t chr_val_handle; uint8_t idx; };
struct ble_store_key_csfc { ble_addr_t peer_addr; uint8_t idx; };
union  ble_store_key {
    struct ble_store_key_cccd cccd;
    struct ble_store_key_csfc csfc;
};

struct ble_store_status_event {
    int event_code;
    union {
        struct { int obj_type; const union ble_store_value *value; } overflow;
        struct { int obj_type; uint16_t conn_handle; } full;
    };
};

extern int g_stub_delete_peer_calls;
int ble_store_util_delete_peer(const ble_addr_t *peer_id_addr);

extern int g_stub_bonded_peers;
int ble_store_util_bonded_peers(ble_addr_t *out_peer_id_addrs, int *out_num_peers, int max_peers);

#endif
