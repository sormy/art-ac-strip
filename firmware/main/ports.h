#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // port_power_on_policy_t, ports_sm_err_t, PORTS_COUNT

typedef void (*ports_event_cb_t)(port_mask_t mask);   // emitted after every state change

esp_err_t ports_init(void);   // resolve startup state from config, drive relays, then run
void      ports_set_event_cb(ports_event_cb_t cb);

port_mask_t ports_get_state(void);   // current on/off bitmask

ports_sm_err_t ports_set_port(uint8_t port, bool on);
ports_sm_err_t ports_toggle  (uint8_t port);
ports_sm_err_t ports_set_mask(port_mask_t mask);
ports_sm_err_t ports_all_on  (void);
ports_sm_err_t ports_all_off (void);

void      ports_get_policies(port_power_on_policy_t out[PORTS_COUNT]);
esp_err_t ports_set_policies(const port_power_on_policy_t in[PORTS_COUNT]);   // persists; next-boot policy

port_power_on_policy_t ports_get_system_policy(void);
esp_err_t              ports_set_system_policy(port_power_on_policy_t policy);   // off/on/last
