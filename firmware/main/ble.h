#pragma once

#include <stdbool.h>

#include <sdkconfig.h>

#include <esp_err.h>

esp_err_t ble_init(const char *device_name);

// Both bonding and open+hmac enrol a credential (a bond / a secret) during a button-gated
// window; pure open has nothing to enrol, so the whole window is compiled out.
#if CONFIG_APP_BLE_SECURITY_BONDING_REQUIRED || CONFIG_APP_BLE_HMAC_AUTH
#define APP_BLE_ENROLLMENT_WINDOW 1

// Open the window for CONFIG_APP_BLE_PAIRING_WINDOW_SEC (LED breathe). Outside it, no new
// credential is admitted; it also closes early on a short press (or, bonding-only, a new bond).
void ble_enter_pairing_window(void);
void ble_cancel_pairing(void);
bool ble_pairing_open(void);
#endif

// Tell bonded centrals the GATT table changed (call after a firmware update) so they re-discover
// instead of acting on a stale cached attribute table. They receive it on their next connect.
void ble_announce_gatt_change(void);
