#pragma once

#include <stdbool.h>

#include <esp_err.h>

esp_err_t ble_init(const char *device_name);

// Accept new bonds for CONFIG_APP_BLE_PAIRING_WINDOW_SEC (LED fast-blink). Bonded clients
// reconnect anytime; outside the window the stack won't persist a new bond. The window also
// closes early on a new bond (CONFIG_APP_BLE_CLOSE_PAIRING_ON_BOND) or via ble_cancel_pairing.
void ble_enter_pairing_window(void);
void ble_cancel_pairing(void);
bool ble_pairing_open(void);

// Tell bonded centrals the GATT table changed (call after a firmware update) so they re-discover
// instead of acting on a stale cached attribute table. They receive it on their next connect.
void ble_announce_gatt_change(void);
