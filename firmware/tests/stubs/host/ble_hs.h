#ifndef H_BLE_HS_
#define H_BLE_HS_

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"
#include "host/ble_uuid.h"
#include "os/os_mbuf.h"

#define BLE_HS_CONN_HANDLE_NONE  0xFFFF
#define BLE_HS_FOREVER           0x7FFFFFFF

#define BLE_HS_ADV_F_DISC_GEN    0x02
#define BLE_HS_ADV_F_BREDR_UNSUP 0x04

#define BLE_ATT_ERR_INSUFFICIENT_AUTHEN 0x05
#define BLE_ATT_ERR_REQ_NOT_SUPPORTED  0x06
#define BLE_ATT_ERR_INSUFFICIENT_RES   0x11

#define BLE_HS_ENOMEM 6
#define BLE_HS_EREJECT 16

#define BLE_ERR_CONN_REJ_RESOURCES  0x0D
#define BLE_ERR_REM_USER_CONN_TERM  0x13
#define BLE_ERR_CONN_TERM_LOCAL     0x16

#define BLE_HS_IO_NO_INPUT_OUTPUT   3
#define BLE_OWN_ADDR_PUBLIC         0
#define BLE_SM_PAIR_KEY_DIST_ENC    0x01
#define BLE_SM_PAIR_KEY_DIST_ID     0x02

typedef struct { uint8_t type; uint8_t val[6]; } ble_addr_t;

union ble_store_value;
union ble_store_key;
struct ble_store_status_event;

struct ble_hs_cfg_stub {
    void (*sync_cb)(void);
    void (*reset_cb)(int reason);
    unsigned sm_bonding;
    unsigned sm_sc;
    unsigned sm_mitm;
    unsigned sm_io_cap;
    unsigned sm_our_key_dist;
    unsigned sm_their_key_dist;
    int (*store_write_cb)(int obj_type, const union ble_store_value *val);
    int (*store_read_cb)(int obj_type, const union ble_store_key *key, union ble_store_value *val);
    int (*store_status_cb)(struct ble_store_status_event *event, void *arg);
};
extern struct ble_hs_cfg_stub ble_hs_cfg;

struct ble_hs_adv_fields {
    uint8_t  flags;
    uint8_t *name;
    uint8_t  name_len;
    uint8_t  name_is_complete;
    uint8_t *mfg_data;
    uint8_t  mfg_data_len;
};

// Mbuf alloc + flatten helpers. ble.c uses these on every notify + on every write.
int             ble_hs_mbuf_to_flat(struct os_mbuf *om, void *buf, uint16_t max, uint16_t *out_len);
struct os_mbuf *ble_hs_mbuf_from_flat(const void *data, uint16_t len);

int ble_hs_id_infer_auto(uint8_t priv, uint8_t *out_addr_type);

#endif
