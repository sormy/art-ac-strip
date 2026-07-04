#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <sdkconfig.h>

#define PORTS_COUNT     ((uint8_t)CONFIG_APP_PORTS_COUNT)        // 1..PORTS_FW_MAX, board-specific (Kconfig)
#define PORTS_FW_MAX    16u   // uint16_t mask capacity; widen the mask to raise this toward the 255 protocol max
#define PORTS_MASK_ALL  ((uint16_t)((1u << PORTS_COUNT) - 1u))   // all-ports bitmask

_Static_assert(PORTS_COUNT >= 1 && PORTS_COUNT <= PORTS_FW_MAX,
               "CONFIG_APP_PORTS_COUNT exceeds the uint16_t port mask — widen the mask "
               "(uint32/uint64/byte array) to raise the outlet ceiling toward the 255 protocol max");

typedef enum {
    PORT_POLICY_OFF        = 0,
    PORT_POLICY_ON         = 1,
    PORT_POLICY_LAST_STATE = 2,
    PORT_POLICY_INHERIT    = 3,   // follow the system policy (off/on/last)
} port_power_on_policy_t;

typedef enum {
    PORTS_SM_OK = 0,
    PORTS_SM_ERR_PORT_RANGE,   // port index or mask bit outside 0..PORTS_COUNT-1
    PORTS_SM_ERR_BAD_POLICY,   // port_power_on_policy_t value out of range
    PORTS_SM_ERR_HARDWARE,     // relay GPIO write failed; ports.c rolled the SM back
} ports_sm_err_t;

typedef struct {
    uint16_t mask;   // bit n = port n ON
} ports_sm_t;

void     ports_sm_reset(ports_sm_t *s);
uint16_t ports_sm_mask(const ports_sm_t *s);

// Pure restore: OFF→0, ON→1, LAST_STATE→bit from last_state_mask, INHERIT→follow
// system_policy (itself off/on/last). Invalid policy → OFF.
uint16_t ports_sm_resolve_startup(const port_power_on_policy_t behavior[PORTS_COUNT],
                                  uint16_t last_state_mask, port_power_on_policy_t system_policy);

// True if any port effectively resolves to LAST_STATE (INHERIT ports follow system_policy). When false,
// last-state is never read at startup, so it needn't be persisted.
bool ports_sm_any_last_state(const port_power_on_policy_t behavior[PORTS_COUNT],
                             port_power_on_policy_t system_policy);

ports_sm_err_t ports_sm_set_port(ports_sm_t *s, uint8_t port, bool on);
ports_sm_err_t ports_sm_toggle  (ports_sm_t *s, uint8_t port);
ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, uint16_t mask);   // reject bits >= PORTS_COUNT
void           ports_sm_all_on  (ports_sm_t *s);
void           ports_sm_all_off (ports_sm_t *s);
