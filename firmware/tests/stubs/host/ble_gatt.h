#ifndef H_BLE_GATT_
#define H_BLE_GATT_

#include <stddef.h>
#include <stdint.h>

#include "host/ble_uuid.h"
#include "os/os_mbuf.h"

#define BLE_GATT_SVC_TYPE_PRIMARY  1

#define BLE_GATT_CHR_F_READ       0x02
#define BLE_GATT_CHR_F_WRITE      0x08
#define BLE_GATT_CHR_F_NOTIFY     0x10
#define BLE_GATT_CHR_F_READ_ENC   0x0200
#define BLE_GATT_CHR_F_WRITE_ENC  0x1000

#define BLE_GATT_ACCESS_OP_READ_CHR   0x01
#define BLE_GATT_ACCESS_OP_WRITE_CHR  0x03

struct ble_gatt_access_ctxt {
    uint8_t          op;
    struct os_mbuf  *om;
};

typedef int (*ble_gatt_access_fn)(uint16_t conn_handle, uint16_t attr_handle,
                                   struct ble_gatt_access_ctxt *ctxt, void *arg);

struct ble_gatt_chr_def {
    const ble_uuid_t   *uuid;
    ble_gatt_access_fn  access_cb;
    void               *arg;
    uint16_t           *val_handle;
    uint16_t            flags;
};

struct ble_gatt_svc_def {
    uint8_t                       type;
    const ble_uuid_t             *uuid;
    const struct ble_gatt_chr_def *characteristics;
};

extern const struct ble_gatt_svc_def *g_stub_registered_svcs;

int ble_gatts_count_cfg(const struct ble_gatt_svc_def *svcs);
int ble_gatts_add_svcs (const struct ble_gatt_svc_def *svcs);
int ble_gatts_notify_custom(uint16_t conn_handle, uint16_t attr_handle, struct os_mbuf *om);

extern int g_stub_notify_calls;
extern uint16_t g_stub_last_notify_conn;
extern uint16_t g_stub_last_notify_attr;
extern uint8_t  g_stub_last_notify_data[256];
extern uint16_t g_stub_last_notify_len;

#endif
