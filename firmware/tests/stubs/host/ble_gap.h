#ifndef H_BLE_GAP_
#define H_BLE_GAP_

#include <stdint.h>

#include "host/ble_hs.h"
#include "host/ble_gatt.h"

#define BLE_GAP_EVENT_CONNECT          0
#define BLE_GAP_EVENT_DISCONNECT       1
#define BLE_GAP_EVENT_CONN_UPDATE      2
#define BLE_GAP_EVENT_CONN_UPDATE_REQ  3
#define BLE_GAP_EVENT_ENC_CHANGE       4
#define BLE_GAP_EVENT_REPEAT_PAIRING   13
#define BLE_GAP_EVENT_SUBSCRIBE        12
#define BLE_GAP_SUBSCRIBE_REASON_WRITE   1
#define BLE_GAP_SUBSCRIBE_REASON_TERM    2
#define BLE_GAP_SUBSCRIBE_REASON_RESTORE 3
#define BLE_GAP_EVENT_MTU              16
#define BLE_GAP_EVENT_PARING_COMPLETE  27   // NimBLE's spelling (sic): missing the second 'I'

#define BLE_GAP_REPEAT_PAIRING_RETRY   1
#define BLE_GAP_REPEAT_PAIRING_IGNORE  2

#define BLE_GAP_CONN_MODE_UND  2
#define BLE_GAP_DISC_MODE_GEN  2

struct ble_gap_upd_params {
    uint16_t itvl_min;
    uint16_t itvl_max;
    uint16_t latency;
    uint16_t supervision_timeout;
};

struct ble_gap_adv_params {
    uint8_t  conn_mode;
    uint8_t  disc_mode;
    uint16_t itvl_min;
    uint16_t itvl_max;
};

struct ble_gap_event {
    uint8_t type;
    union {
        struct { int status; uint16_t conn_handle; }                  connect;
        struct { int reason; struct { uint16_t conn_handle; } conn; } disconnect;
        struct { struct ble_gap_upd_params *self_params; }            conn_update_req;
        struct { uint16_t conn_handle; uint16_t value; }              mtu;
        struct { int status; uint16_t conn_handle; }                  enc_change;
        struct { int status; uint16_t conn_handle; }                  pairing_complete;
        struct { uint16_t conn_handle; }                              repeat_pairing;
        struct {
            uint16_t conn_handle;
            uint16_t attr_handle;
            uint8_t  reason;
            uint8_t  cur_notify;
            uint8_t  cur_indicate;
        } subscribe;
    };
};

struct ble_gap_sec_state {
    uint8_t encrypted;
    uint8_t authenticated;
    uint8_t bonded;
};

struct ble_gap_conn_desc {
    ble_addr_t peer_id_addr;
    ble_addr_t peer_ota_addr;
    struct ble_gap_sec_state sec_state;
};

extern int g_stub_conn_bonded;   // ble_gap_conn_find reports this as desc.sec_state.bonded
extern int g_stub_conn_find_err; // non-zero → ble_gap_conn_find fails (no live connection)

typedef int (*ble_gap_event_fn)(struct ble_gap_event *event, void *arg);

extern int      g_stub_adv_active;
extern int      g_stub_adv_start_calls;
extern int      g_stub_terminate_calls;
extern uint16_t g_stub_last_terminate_handle;
extern int      g_stub_update_params_calls;
extern ble_gap_event_fn g_stub_gap_event_cb;     // captured by ble_gap_adv_start

extern int g_stub_adv_rsp_set_fields_calls;
extern uint8_t g_stub_last_adv_mfg[8];
extern uint8_t g_stub_last_adv_mfg_len;

int  ble_gap_adv_active(void);
int  ble_gap_adv_set_fields(const struct ble_hs_adv_fields *fields);
int  ble_gap_adv_rsp_set_fields(const struct ble_hs_adv_fields *fields);
int  ble_gap_adv_start(uint8_t own_addr_type, const void *direct_addr, int32_t duration_ms,
                       const struct ble_gap_adv_params *params, ble_gap_event_fn cb, void *arg);
int  ble_gap_terminate(uint16_t conn_handle, uint8_t reason);
int  ble_gap_update_params(uint16_t conn_handle, const struct ble_gap_upd_params *p);
int  ble_gap_conn_find(uint16_t conn_handle, struct ble_gap_conn_desc *out_desc);

extern int g_stub_unpair_oldest_calls;
int  ble_gap_unpair_oldest_peer(void);

#endif
