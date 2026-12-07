#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // port_mask_t, port_power_on_policy_t, PORTS_COUNT

// Transport-neutral control surface: BLE and REST decode their wire format, call these, and map
// api_err_t back to their own error codes.

#define API_MAX_SUBSCRIBERS 4

typedef enum {
    API_OK = 0,
    API_ERR_BAD_ARG,    // well-formed request, invalid value (port out of range, bad policy)
    API_ERR_HARDWARE,   // relay write failed; state rolled back
    API_ERR_STORAGE,    // persisting the change failed
} api_err_t;

typedef enum {
    API_EVENT_PORTS,    // outlet state changed; `ports` carries the new mask
    API_EVENT_POLICY,   // power-on policy changed; read it with api_policy_get
} api_event_kind_t;

typedef struct {
    api_event_kind_t kind;
    port_mask_t      ports;
} api_event_t;

typedef void (*api_subscriber_t)(const api_event_t *event);

esp_err_t api_init(void);                    // no subscribers; takes the ports event feed
bool      api_subscribe(api_subscriber_t cb); // false when the list is full

port_mask_t api_ports_get(void);
api_err_t   api_port_set(uint8_t port, bool on);
api_err_t   api_port_toggle(uint8_t port);
api_err_t   api_ports_apply(port_mask_t mask);
api_err_t   api_ports_all(bool on);

void      api_policy_get(port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t *system);
api_err_t api_policy_set(const port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t system);
