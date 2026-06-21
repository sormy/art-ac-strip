#include "ports_sm.h"

#include <string.h>

void ports_sm_reset(ports_sm_t *s) {
    memset(s, 0, sizeof *s);
}

uint16_t ports_sm_mask(const ports_sm_t *s) {
    return s->mask;
}

uint16_t ports_sm_resolve_startup(const port_power_on_policy_t behavior[PORTS_COUNT],
                                  uint16_t last_state_mask, port_power_on_policy_t system_policy) {
    uint16_t mask = 0;
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        port_power_on_policy_t p = (behavior[i] == PORT_POLICY_INHERIT) ? system_policy : behavior[i];
        bool on = (p == PORT_POLICY_ON) ||
                  (p == PORT_POLICY_LAST_STATE && (last_state_mask & (uint16_t)(1u << i)));
        if (on) mask |= (uint16_t)(1u << i);
    }
    return mask;
}

bool ports_sm_any_last_state(const port_power_on_policy_t behavior[PORTS_COUNT],
                             port_power_on_policy_t system_policy) {
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        port_power_on_policy_t p = (behavior[i] == PORT_POLICY_INHERIT) ? system_policy : behavior[i];
        if (p == PORT_POLICY_LAST_STATE) return true;
    }
    return false;
}

ports_sm_err_t ports_sm_set_port(ports_sm_t *s, uint8_t port, bool on) {
    if (port >= PORTS_COUNT) return PORTS_SM_ERR_PORT_RANGE;
    if (on) s->mask |=  (uint16_t)(1u << port);
    else    s->mask &= (uint16_t)~(1u << port);
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_toggle(ports_sm_t *s, uint8_t port) {
    if (port >= PORTS_COUNT) return PORTS_SM_ERR_PORT_RANGE;
    s->mask ^= (uint16_t)(1u << port);
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, uint16_t mask) {
    if (mask & (uint16_t)~PORTS_MASK_ALL) return PORTS_SM_ERR_PORT_RANGE;
    s->mask = mask;
    return PORTS_SM_OK;
}

void ports_sm_all_on(ports_sm_t *s)  { s->mask = PORTS_MASK_ALL; }
void ports_sm_all_off(ports_sm_t *s) { s->mask = 0; }
