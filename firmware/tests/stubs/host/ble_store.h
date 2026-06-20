#ifndef H_BLE_STORE_
#define H_BLE_STORE_

#include "host/ble_hs.h"   // ble_addr_t

#define BLE_STORE_OBJ_TYPE_OUR_SEC   1
#define BLE_STORE_OBJ_TYPE_PEER_SEC  2
#define BLE_STORE_OBJ_TYPE_CCCD      3

union ble_store_value;   // opaque — ble.c only passes the pointer through

extern int g_stub_delete_peer_calls;
int ble_store_util_delete_peer(const ble_addr_t *peer_id_addr);

#endif
