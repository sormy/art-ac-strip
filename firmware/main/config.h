#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // port_power_on_policy_t, PORTS_COUNT

esp_err_t config_init(void);   // open NVS, load per-port policies + last-state (factory when absent)

void        config_get_policies(port_power_on_policy_t out[PORTS_COUNT]);
port_mask_t config_get_last_state(void);

esp_err_t config_set_policies(const port_power_on_policy_t in[PORTS_COUNT]);   // write + commit
esp_err_t config_set_last_state(port_mask_t mask);                            // write + commit

// System policy that ports set to PORT_POLICY_INHERIT follow (off/on/last only).
port_power_on_policy_t config_get_system_policy(void);
esp_err_t              config_set_system_policy(port_power_on_policy_t policy);   // write + commit

#define CONFIG_NAME_MAX 32   // bytes of UTF-8, not counting the terminator

void      config_get_name(char out[CONFIG_NAME_MAX + 1]);   // "" while unset
esp_err_t config_set_name(const char *name);               // "" clears; write + commit

// True once after each firmware change (compares the running build's ELF id to the stored one,
// then records the new id). Lets BLE force bonded centrals to re-discover a changed GATT.
bool config_firmware_changed(void);

// Erase the whole NVS partition (this config + NimBLE bonds). Caller reboots afterwards.
esp_err_t config_factory_reset(void);
