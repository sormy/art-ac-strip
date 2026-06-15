#include "device_id.h"

#include <stdio.h>

#include <esp_check.h>
#include <esp_log.h>
#include <esp_mac.h>

static const char *TAG = "device_id";
static char        s_name[DEVICE_ID_LEN];

void device_id_format(const uint8_t mac[6], char out[DEVICE_ID_LEN]) {
    snprintf(out, DEVICE_ID_LEN, DEVICE_ID_PREFIX "%02x%02x%02x", mac[3], mac[4], mac[5]);
}

esp_err_t device_id_init(void) {
    uint8_t mac[6];
    ESP_RETURN_ON_ERROR(esp_read_mac(mac, ESP_MAC_BT), TAG, "read_mac");
    device_id_format(mac, s_name);
    ESP_LOGI(TAG, "%s", s_name);
    return ESP_OK;
}

const char *device_id_get(void) { return s_name; }
