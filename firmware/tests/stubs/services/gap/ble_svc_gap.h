#ifndef H_BLE_SVC_GAP_
#define H_BLE_SVC_GAP_

void ble_svc_gap_init(void);
int  ble_svc_gap_device_name_set(const char *name);

extern int  g_stub_svc_gap_init_calls;
extern char g_stub_svc_gap_device_name[64];

#endif
