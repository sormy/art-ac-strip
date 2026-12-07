#include "config.h"

#include <string.h>

port_power_on_policy_t g_fake_config_policies[PORTS_COUNT];
port_mask_t    g_fake_config_last_state;
port_mask_t    g_fake_config_last_state_written;
int            g_fake_config_set_last_state_calls = 0;
int            g_fake_config_set_policies_calls   = 0;
esp_err_t      g_fake_config_set_last_state_err   = 0;

esp_err_t config_init(void) { return 0; }

char      g_fake_config_name[CONFIG_NAME_MAX + 1];
esp_err_t g_fake_config_set_name_err;

void config_get_name(char out[CONFIG_NAME_MAX + 1]) { memcpy(out, g_fake_config_name, sizeof g_fake_config_name); }

esp_err_t config_set_name(const char *name) {
    if (g_fake_config_set_name_err) return g_fake_config_set_name_err;
    strcpy(g_fake_config_name, name);
    return 0;
}

void config_get_policies(port_power_on_policy_t out[PORTS_COUNT]) {
    memcpy(out, g_fake_config_policies, sizeof g_fake_config_policies);
}

port_mask_t config_get_last_state(void) { return g_fake_config_last_state; }

esp_err_t config_set_policies(const port_power_on_policy_t in[PORTS_COUNT]) {
    g_fake_config_set_policies_calls++;
    memcpy(g_fake_config_policies, in, sizeof g_fake_config_policies);
    return 0;
}

esp_err_t config_set_last_state(port_mask_t mask) {
    g_fake_config_set_last_state_calls++;
    g_fake_config_last_state_written = mask;
    if (g_fake_config_set_last_state_err) return g_fake_config_set_last_state_err;
    g_fake_config_last_state = mask;
    return 0;
}

port_power_on_policy_t g_fake_config_system_policy = PORT_POLICY_OFF;
int            g_fake_config_set_system_calls = 0;

port_power_on_policy_t config_get_system_policy(void) { return g_fake_config_system_policy; }

esp_err_t config_set_system_policy(port_power_on_policy_t policy) {
    g_fake_config_set_system_calls++;
    g_fake_config_system_policy = policy;
    return 0;
}

int       g_fake_config_factory_reset_calls = 0;
esp_err_t g_fake_config_factory_reset_ret = ESP_OK;
esp_err_t config_factory_reset(void) {
    g_fake_config_factory_reset_calls++;
    return g_fake_config_factory_reset_ret;
}
