#include "ports_sm.h"

#include <string.h>

void ports_sm_reset(ports_sm_t *s) {
    memset(s, 0, sizeof *s);
}

port_mask_t ports_sm_mask(const ports_sm_t *s) {
    return s->mask;
}

port_mask_t ports_sm_resolve_startup(const port_power_on_policy_t behavior[PORTS_COUNT],
                                     port_mask_t last_state, port_power_on_policy_t system_policy) {
    port_mask_t mask;
    memset(mask.b, 0, PORTS_MASK_BYTES);
    for (uint8_t i = 0; i < PORTS_COUNT; i++) {
        port_power_on_policy_t p = (behavior[i] == PORT_POLICY_INHERIT) ? system_policy : behavior[i];
        bool on = (p == PORT_POLICY_ON) ||
                  (p == PORT_POLICY_LAST_STATE && port_mask_get(&last_state, i));
        if (on) port_mask_put(&mask, i, true);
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
    port_mask_put(&s->mask, port, on);
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_toggle(ports_sm_t *s, uint8_t port) {
    if (port >= PORTS_COUNT) return PORTS_SM_ERR_PORT_RANGE;
    port_mask_put(&s->mask, port, !port_mask_get(&s->mask, port));
    return PORTS_SM_OK;
}

ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, port_mask_t mask) {
    if (!port_mask_within_n(&mask)) return PORTS_SM_ERR_PORT_RANGE;
    s->mask = mask;
    return PORTS_SM_OK;
}

void ports_sm_all_on(ports_sm_t *s)  { s->mask = port_mask_full(); }
void ports_sm_all_off(ports_sm_t *s) { memset(s->mask.b, 0, PORTS_MASK_BYTES); }
