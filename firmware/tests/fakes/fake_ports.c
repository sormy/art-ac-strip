#include "ports.h"

#include <string.h>

ports_event_cb_t g_fake_ports_cb;
port_mask_t      g_fake_ports_state;
ports_sm_err_t   g_fake_ports_set_ret;
esp_err_t        g_fake_ports_set_policies_ret;

int      g_fake_ports_set_mask_calls;
int      g_fake_ports_set_port_calls;
int      g_fake_ports_toggle_calls;
int      g_fake_ports_all_on_calls;
int      g_fake_ports_all_off_calls;
int      g_fake_ports_set_policies_calls;
port_mask_t g_fake_ports_last_mask;
uint8_t  g_fake_ports_last_port;
bool     g_fake_ports_last_on;

port_power_on_policy_t g_fake_ports_policies[PORTS_COUNT];

esp_err_t ports_init(void) { return 0; }
void      ports_set_event_cb(ports_event_cb_t cb) { g_fake_ports_cb = cb; }
port_mask_t ports_get_state(void) { return g_fake_ports_state; }

ports_sm_err_t ports_set_port(uint8_t port, bool on) {
    g_fake_ports_set_port_calls++;
    g_fake_ports_last_port = port;
    g_fake_ports_last_on = on;
    return g_fake_ports_set_ret;
}

ports_sm_err_t ports_toggle(uint8_t port) {
    g_fake_ports_toggle_calls++;
    g_fake_ports_last_port = port;
    return g_fake_ports_set_ret;
}

ports_sm_err_t ports_set_mask(port_mask_t mask) {
    g_fake_ports_set_mask_calls++;
    g_fake_ports_last_mask = mask;
    return g_fake_ports_set_ret;
}

ports_sm_err_t ports_all_on(void)  { g_fake_ports_all_on_calls++;  return g_fake_ports_set_ret; }
ports_sm_err_t ports_all_off(void) { g_fake_ports_all_off_calls++; return g_fake_ports_set_ret; }

void ports_get_policies(port_power_on_policy_t out[PORTS_COUNT]) {
    memcpy(out, g_fake_ports_policies, sizeof g_fake_ports_policies);
}

esp_err_t ports_set_policies(const port_power_on_policy_t in[PORTS_COUNT]) {
    g_fake_ports_set_policies_calls++;
    memcpy(g_fake_ports_policies, in, sizeof g_fake_ports_policies);
    return g_fake_ports_set_policies_ret;
}

port_power_on_policy_t g_fake_ports_system_policy = PORT_POLICY_OFF;
int            g_fake_ports_set_system_calls = 0;
esp_err_t      g_fake_ports_set_system_ret = 0;

port_power_on_policy_t ports_get_system_policy(void) { return g_fake_ports_system_policy; }

esp_err_t ports_set_system_policy(port_power_on_policy_t policy) {
    g_fake_ports_set_system_calls++;
    g_fake_ports_system_policy = policy;
    return g_fake_ports_set_system_ret;
}
