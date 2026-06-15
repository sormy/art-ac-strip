#ifndef __ESP_MAC_H__
#define __ESP_MAC_H__

#include <stdint.h>
#include <string.h>

#include "esp_err.h"

typedef enum {
    ESP_MAC_WIFI_STA = 0,
    ESP_MAC_WIFI_SOFTAP,
    ESP_MAC_BT,
    ESP_MAC_ETH,
} esp_mac_type_t;

extern uint8_t   g_stub_mac[6];
extern esp_err_t g_stub_read_mac_err;

static inline esp_err_t esp_read_mac(uint8_t *out, esp_mac_type_t type) {
    (void)type;
    if (g_stub_read_mac_err != ESP_OK) return g_stub_read_mac_err;
    memcpy(out, g_stub_mac, 6);
    return ESP_OK;
}

#endif
