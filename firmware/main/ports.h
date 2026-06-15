#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // port_default_t, ports_sm_err_t, PORTS_COUNT

typedef void (*ports_event_cb_t)(uint8_t mask);   // emitted after every state change

esp_err_t ports_init(void);   // resolve startup state from config, drive relays, then run
void      ports_set_event_cb(ports_event_cb_t cb);

uint8_t   ports_get_state(void);   // current on/off bitmask

ports_sm_err_t ports_set_port(uint8_t port, bool on);
ports_sm_err_t ports_toggle  (uint8_t port);
ports_sm_err_t ports_set_mask(uint8_t mask);
ports_sm_err_t ports_all_on  (void);
ports_sm_err_t ports_all_off (void);

void      ports_get_defaults(port_default_t out[PORTS_COUNT]);
esp_err_t ports_set_defaults(const port_default_t in[PORTS_COUNT]);   // persists; next-boot policy

port_default_t ports_get_system_default(void);
esp_err_t      ports_set_system_default(port_default_t policy);       // off/on/last
