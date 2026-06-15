#include "config.h"

#include <string.h>

port_default_t g_fake_config_defaults[PORTS_COUNT];
uint8_t        g_fake_config_last_state          = 0;
uint8_t        g_fake_config_last_state_written   = 0;
int            g_fake_config_set_last_state_calls = 0;
int            g_fake_config_set_defaults_calls   = 0;
esp_err_t      g_fake_config_set_last_state_err   = 0;

esp_err_t config_init(void) { return 0; }

void config_get_defaults(port_default_t out[PORTS_COUNT]) {
    memcpy(out, g_fake_config_defaults, sizeof g_fake_config_defaults);
}

uint8_t config_get_last_state(void) { return g_fake_config_last_state; }

esp_err_t config_set_defaults(const port_default_t in[PORTS_COUNT]) {
    g_fake_config_set_defaults_calls++;
    memcpy(g_fake_config_defaults, in, sizeof g_fake_config_defaults);
    return 0;
}

esp_err_t config_set_last_state(uint8_t mask) {
    g_fake_config_set_last_state_calls++;
    g_fake_config_last_state_written = mask;
    if (g_fake_config_set_last_state_err) return g_fake_config_set_last_state_err;
    g_fake_config_last_state = mask;
    return 0;
}

port_default_t g_fake_config_system_default = PORT_DEFAULT_OFF;
int            g_fake_config_set_system_calls = 0;

port_default_t config_get_system_default(void) { return g_fake_config_system_default; }

esp_err_t config_set_system_default(port_default_t policy) {
    g_fake_config_set_system_calls++;
    g_fake_config_system_default = policy;
    return 0;
}

esp_err_t config_factory_reset(void) { return 0; }
