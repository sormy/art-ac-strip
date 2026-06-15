#pragma once

#include <stdbool.h>
#include <stdint.h>

#define PORTS_COUNT     6u
#define PORTS_MASK_ALL  ((uint8_t)((1u << PORTS_COUNT) - 1u))   // 0x3F

typedef enum {
    PORT_DEFAULT_OFF        = 0,
    PORT_DEFAULT_ON         = 1,
    PORT_DEFAULT_LAST_STATE = 2,
    PORT_DEFAULT_SYSTEM     = 3,   // inherit the system-default policy (off/on/last)
} port_default_t;

typedef enum {
    PORTS_SM_OK = 0,
    PORTS_SM_ERR_PORT_RANGE,   // port index or mask bit outside 0..PORTS_COUNT-1
    PORTS_SM_ERR_BAD_DEFAULT,  // port_default_t value out of range
    PORTS_SM_ERR_HARDWARE,     // relay GPIO write failed; ports.c rolled the SM back
} ports_sm_err_t;

typedef struct {
    uint8_t mask;   // bit n = port n ON
} ports_sm_t;

void    ports_sm_reset(ports_sm_t *s);
uint8_t ports_sm_mask(const ports_sm_t *s);

// Pure restore: OFF→0, ON→1, LAST_STATE→bit from last_state_mask, SYSTEM→follow
// system_policy (itself off/on/last). Invalid policy → OFF.
uint8_t ports_sm_resolve_startup(const port_default_t behavior[PORTS_COUNT],
                                 uint8_t last_state_mask, port_default_t system_policy);

// True if any port effectively resolves to LAST_STATE (SYSTEM ports follow system_policy). When false,
// last-state is never read at startup, so it needn't be persisted.
bool ports_sm_any_last_state(const port_default_t behavior[PORTS_COUNT], port_default_t system_policy);

ports_sm_err_t ports_sm_set_port(ports_sm_t *s, uint8_t port, bool on);
ports_sm_err_t ports_sm_toggle  (ports_sm_t *s, uint8_t port);
ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, uint8_t mask);   // reject bits >= PORTS_COUNT
void           ports_sm_all_on  (ports_sm_t *s);
void           ports_sm_all_off (ports_sm_t *s);
