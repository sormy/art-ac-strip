#include "ports_sm.h"

#include <string.h>

void ports_sm_reset(ports_sm_t *s) {
    memset(s, 0, sizeof *s);
}

uint8_t ports_sm_mask(const ports_sm_t *s) {
    return s->mask;
}

uint8_t ports_sm_resolve_startup(const port_default_t behavior[PORTS_COUNT],
                                 uint8_t last_state_mask, port_default_t system_policy) {
    uint8_t mask = 0;
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        port_default_t p = (behavior[i] == PORT_DEFAULT_SYSTEM) ? system_policy : behavior[i];
        bool on = (p == PORT_DEFAULT_ON) ||
                  (p == PORT_DEFAULT_LAST_STATE && (last_state_mask & (uint8_t)(1u << i)));
        if (on) mask |= (uint8_t)(1u << i);
    }
    return mask;
}

bool ports_sm_any_last_state(const port_default_t behavior[PORTS_COUNT], port_default_t system_policy) {
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        port_default_t p = (behavior[i] == PORT_DEFAULT_SYSTEM) ? system_policy : behavior[i];
        if (p == PORT_DEFAULT_LAST_STATE) return true;
    }
    return false;
}

ports_sm_err_t ports_sm_set_port(ports_sm_t *s, uint8_t port, bool on) {
    if (port >= PORTS_COUNT) return PORTS_SM_ERR_PORT_RANGE;
    if (on) s->mask |=  (uint8_t)(1u << port);
    else    s->mask &= (uint8_t)~(1u << port);
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_toggle(ports_sm_t *s, uint8_t port) {
    if (port >= PORTS_COUNT) return PORTS_SM_ERR_PORT_RANGE;
    s->mask ^= (uint8_t)(1u << port);
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, uint8_t mask) {
    if (mask & (uint8_t)~PORTS_MASK_ALL) return PORTS_SM_ERR_PORT_RANGE;
    s->mask = mask;
    return PORTS_SM_OK;
}

void ports_sm_all_on(ports_sm_t *s)  { s->mask = PORTS_MASK_ALL; }
void ports_sm_all_off(ports_sm_t *s) { s->mask = 0; }
