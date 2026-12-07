#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "auth.h"
#include "ports_sm.h"
#include "wifi.h"

#define REST_JSON_BASE     384   // a Wi-Fi status with a fully escaped ssid
#define REST_JSON_PER_PORT 10    // "\"inherit\","
#define REST_JSON_MAX      (REST_JSON_BASE + REST_JSON_PER_PORT * PORTS_COUNT)   // fits any document here

// JSON codec for the REST API. Encoders write a complete document into `out` and return false if it
// doesn't fit; decoders ignore unknown fields and reject wrong types or oversize values.

typedef struct {
    const char *id;
    const char *name;       // NULL while unset
    const char *firmware;
    uint8_t     ports;
} rest_info_t;

typedef struct {
    wifi_sm_mode_t mode;              // station or ap
    char           ssid[WIFI_SSID_MAX + 1];
    char           psk[WIFI_PSK_MAX + 1];   // "" for an open network
    bool           has_secret;              // a client secret to enroll with the change (hmac)
    uint8_t        secret[AUTH_SECRET_LEN];
} rest_wifi_put_t;

bool rest_json_info(const rest_info_t *info, char *out, size_t cap);
bool rest_json_wifi_status(const wifi_status_t *status, bool window_open, char *out, size_t cap);
bool rest_json_error(const char *code, const char *detail, char *out, size_t cap);
bool rest_json_counter(uint64_t counter, char *out, size_t cap);   // {"counter":"124"}: a string survives JS
bool rest_json_debug(const char *led, bool window_open, char *out, size_t cap);   // {"led":"SOLID","window":"closed"}
bool rest_json_ports(const port_mask_t *mask, char *out, size_t cap);   // {"on":[true,false,…]}
// {"system":"last","ports":["on","inherit",…]}
bool rest_json_policy(const port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t system, char *out,
                      size_t cap);

// {"mode":"station"|"ap","ssid":"…","psk":"…","secret":"<64 hex>"}; all but mode may be absent.
bool rest_json_wifi_put(const char *body, size_t len, rest_wifi_put_t *out);
bool rest_json_debug_put(const char *body, size_t len, char *command, size_t cap);   // {"command":"reboot"}
bool rest_json_secret_put(const char *body, size_t len, uint8_t secret[AUTH_SECRET_LEN]);   // {"secret":"<64 hex>"}
bool rest_json_ports_put(const char *body, size_t len, port_mask_t *out);   // {"on":[…]}, exactly N
bool rest_json_port_put(const char *body, size_t len, bool *on);           // {"on":true}
bool rest_json_name_put(const char *body, size_t len, char *name, size_t cap);   // {"name":"…"|null}; null → ""
// Both members required; token values only. Which policies are allowed where is api's call.
bool rest_json_policy_put(const char *body, size_t len, port_power_on_policy_t ports[PORTS_COUNT],
                          port_power_on_policy_t *system);
