#pragma once

#include <stdbool.h>

#include <sdkconfig.h>

#include <esp_err.h>

esp_err_t ble_init(const char *device_name);

#if CONFIG_APP_BLE_SECURITY_BONDING_REQUIRED
// Accept new bonds for CONFIG_APP_BLE_PAIRING_WINDOW_SEC (LED breathe). Bonded clients
// reconnect anytime; outside the window the stack won't persist a new bond. The window also
// closes early on a new bond (CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND) or via ble_cancel_pairing.
// Open mode has no credential to enrol, so the whole pairing window is compiled out.
void ble_enter_pairing_window(void);
void ble_cancel_pairing(void);
bool ble_pairing_open(void);
#endif

// Tell bonded centrals the GATT table changed (call after a firmware update) so they re-discover
// instead of acting on a stale cached attribute table. They receive it on their next connect.
void ble_announce_gatt_change(void);
