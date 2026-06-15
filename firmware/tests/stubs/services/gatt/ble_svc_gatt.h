#ifndef H_BLE_SVC_GATT_
#define H_BLE_SVC_GATT_

#include <stdint.h>

void ble_svc_gatt_init(void);
void ble_svc_gatt_changed(uint16_t start_handle, uint16_t end_handle);

extern int      g_stub_svc_gatt_init_calls;
extern int      g_stub_svc_gatt_changed_calls;
extern uint16_t g_stub_svc_gatt_changed_start;
extern uint16_t g_stub_svc_gatt_changed_end;

#endif
