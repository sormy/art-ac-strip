// Scripted wifi: tests set the status and results; calls are recorded.
#include <string.h>

#include "wifi.h"

wifi_status_t g_fake_wifi_status;
wifi_result_t g_fake_wifi_result;
char          g_fake_wifi_call[16];   // "join", "ap", "forget"
char          g_fake_wifi_ssid[WIFI_SSID_MAX + 1];
char          g_fake_wifi_psk[WIFI_PSK_MAX + 1];
bool          g_fake_wifi_in_range;    // the answer wifi_in_range gives
bool          g_fake_wifi_on_setup;    // the answer wifi_is_setup_address gives
uint32_t      g_fake_wifi_asked_ip;    // the address it was asked about

void fake_wifi_reset(void) {
    memset(&g_fake_wifi_status, 0, sizeof g_fake_wifi_status);
    g_fake_wifi_result = WIFI_OK;
    g_fake_wifi_in_range = true;
    g_fake_wifi_on_setup = false;
    g_fake_wifi_asked_ip = 0xffffffffu;
    g_fake_wifi_call[0] = g_fake_wifi_ssid[0] = g_fake_wifi_psk[0] = '\0';
}

static wifi_result_t record(const char *call, const char *ssid, const char *psk) {
    strncpy(g_fake_wifi_call, call, sizeof g_fake_wifi_call - 1);
    strncpy(g_fake_wifi_ssid, ssid, WIFI_SSID_MAX);
    strncpy(g_fake_wifi_psk, psk, WIFI_PSK_MAX);
    return g_fake_wifi_result;
}

esp_err_t wifi_init(const char *device_id) { (void)device_id; return ESP_OK; }

void wifi_get_status(wifi_status_t *out) { *out = g_fake_wifi_status; }

esp_err_t wifi_set_name(const char *name) { (void)name; return ESP_OK; }

bool wifi_creds_valid(const char *ssid, const char *psk, bool station) {
    (void)ssid; (void)psk; (void)station;
    return g_fake_wifi_result != WIFI_ERR_BAD_ARG;
}

bool wifi_in_range(const char *ssid) { (void)ssid; return g_fake_wifi_in_range; }

wifi_result_t wifi_join(const char *ssid, const char *psk) { return record("join", ssid, psk); }
wifi_result_t wifi_set_ap(const char *ssid, const char *psk) { return record("ap", ssid, psk); }
wifi_result_t wifi_forget(void) { return record("forget", "", ""); }

bool wifi_is_setup_address(uint32_t local_ip) {
    g_fake_wifi_asked_ip = local_ip;
    return g_fake_wifi_on_setup;
}
