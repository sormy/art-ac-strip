#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>
#include <sdkconfig.h>

#include "wifi_sm.h"

#define WIFI_SSID_MAX     32   // 802.11 limit, without the terminator
#define WIFI_PSK_MIN      8    // WPA2 passphrase bounds
#define WIFI_PSK_MAX      63
#define WIFI_HTTP_PORT    80
#define WIFI_API_VERSION  1        // /v1 and mDNS TXT "v"
#if CONFIG_APP_WIFI_AUTH_HMAC
#define WIFI_SECURITY "hmac"   // /v1/info and mDNS TXT "sec"
#else
#define WIFI_SECURITY "open"
#endif
#define WIFI_AP_IP        "192.168.4.1"   // the strip's address on its own network (setup or AP mode)
#define WIFI_ADDR_UNKNOWN 0u

typedef struct {
    wifi_sm_mode_t  mode;
    wifi_sm_state_t state;
    wifi_sm_error_t last_error;
    bool            setup;                     // the setup network is up
    char            ssid[WIFI_SSID_MAX + 1];   // network joined, being joined, or served; "" when none
    int8_t          rssi;                      // dBm; meaningful only when connected
    uint32_t        ip;                        // network byte order; 0 when the strip has none
    uint8_t         clients;                   // devices joined to the strip's own network
} wifi_status_t;

typedef enum {
    WIFI_OK = 0,
    WIFI_ERR_BAD_ARG,     // ssid/psk length out of bounds
    WIFI_ERR_STORAGE,     // the settings couldn't be saved or erased
} wifi_result_t;

// Station + mDNS up; boots into the saved mode. The setup network follows the pairing window.
// Callers authorize; these functions don't.
esp_err_t wifi_init(const char *device_id);

void wifi_get_status(wifi_status_t *out);

// The strip's label in its mDNS TXT (`name`); "" removes it. The instance name stays the device id.
esp_err_t wifi_set_name(const char *name);

// Whether wifi_join (station) or wifi_set_ap would accept these lengths.
bool wifi_creds_valid(const char *ssid, const char *psk, bool station);

// Scans for the network; blocks for seconds. True when the scan can't run: the join will tell.
bool wifi_in_range(const char *ssid);
// Station mode: try the network in the background, started shortly after so the caller's reply gets
// out; saved only once it gives a lease. A failure lands in wifi_get_status's last_error, the old
// setting kept.
wifi_result_t wifi_join(const char *ssid, const char *psk);
// AP mode: saved at once, applied shortly after so the caller's reply gets out. ssid "" = device id;
// psk "" = open.
wifi_result_t wifi_set_ap(const char *ssid, const char *psk);
wifi_result_t wifi_forget(void);   // back to mode none, applied like wifi_set_ap

// Whether a request to local_ip (network order) came over the setup network. While it's up, an
// unknown address counts as the setup network.
bool wifi_is_setup_address(uint32_t local_ip);
