#pragma once

#include <esp_err.h>

esp_err_t ble_init(const char *device_name);

// Tell bonded centrals the GATT table changed (call after a firmware update) so they re-discover
// instead of acting on a stale cached attribute table. They receive it on their next connect.
void ble_announce_gatt_change(void);
