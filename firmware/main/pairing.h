#pragma once

#include <stdbool.h>

#include <esp_err.h>
#include <sdkconfig.h>

// The button-gated window in which a transport admits one new credential (a bond, a secret, a Wi-Fi
// network). Pure-open BLE has nothing to admit, so the window exists only when some transport enrolls.
#if CONFIG_APP_BLE_SECURITY_BONDED || CONFIG_APP_BLE_HMAC_AUTH || CONFIG_APP_HAS_WIFI
#define PAIRING_ENABLED 1
#endif

#define PAIRING_MAX_OBSERVERS 4

typedef void (*pairing_observer_t)(bool open);

esp_err_t pairing_init(void);   // closed, no observers; creates the timeout timer

// Open for CONFIG_APP_PAIRING_WINDOW_SEC, or CONFIG_APP_SETUP_WINDOW_SEC in a Wi-Fi build (re-opening
// restarts the timeout). The LED breathes while open.
void pairing_open(void);
void pairing_close(const char *why);   // no-op when already closed
bool pairing_is_open(void);
// One credential per window, across radios: claim before admitting one (false when closed or already
// claimed), unclaim if admitting it then fails. A Wi-Fi join with a secret claims without closing.
bool pairing_claim(void);
void pairing_unclaim(void);

// Called after every open/close, in registration order. false when the list is full.
bool pairing_add_observer(pairing_observer_t cb);
