#include "relay.h"

int         g_fake_relay_init_calls     = 0;
int         g_fake_relay_set_calls      = 0;
int         g_fake_relay_set_mask_calls = 0;
port_mask_t g_fake_relay_last_mask;
esp_err_t   g_fake_relay_set_mask_err   = 0;

esp_err_t relay_init(void) {
    g_fake_relay_init_calls++;
    return 0;
}

esp_err_t relay_set(uint8_t port, bool on) {
    (void)port; (void)on;
    g_fake_relay_set_calls++;
    return 0;
}

esp_err_t relay_set_mask(port_mask_t mask) {
    g_fake_relay_set_mask_calls++;
    if (g_fake_relay_set_mask_err) return g_fake_relay_set_mask_err;
    g_fake_relay_last_mask = mask;
    return 0;
}
