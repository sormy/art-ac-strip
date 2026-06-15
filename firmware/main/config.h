#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // port_default_t, PORTS_COUNT

esp_err_t config_init(void);   // open NVS, load defaults[6] + last-state (defaults when absent)

void      config_get_defaults(port_default_t out[PORTS_COUNT]);
uint8_t   config_get_last_state(void);

esp_err_t config_set_defaults(const port_default_t in[PORTS_COUNT]);   // write + commit
esp_err_t config_set_last_state(uint8_t mask);                         // write + commit

// System-default policy that ports set to PORT_DEFAULT_SYSTEM follow (off/on/last only).
port_default_t config_get_system_default(void);
esp_err_t      config_set_system_default(port_default_t policy);       // write + commit

// True once after each firmware change (compares the running build's ELF id to the stored one,
// then records the new id). Lets BLE force bonded centrals to re-discover a changed GATT.
bool config_firmware_changed(void);

// Erase the whole NVS partition (this config + NimBLE bonds). Caller reboots afterwards.
esp_err_t config_factory_reset(void);
