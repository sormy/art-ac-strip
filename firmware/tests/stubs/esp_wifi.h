#ifndef __ESP_WIFI_H__
#define __ESP_WIFI_H__

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "esp_event.h"

typedef enum { WIFI_MODE_NULL = 0, WIFI_MODE_STA, WIFI_MODE_AP, WIFI_MODE_APSTA } wifi_mode_t;
typedef enum { WIFI_IF_STA = 0, WIFI_IF_AP } wifi_interface_t;
typedef enum { WIFI_AUTH_OPEN = 0, WIFI_AUTH_WPA2_PSK = 3, WIFI_AUTH_WPA3_PSK = 6, WIFI_AUTH_WPA2_WPA3_PSK = 7 } wifi_auth_mode_t;
typedef enum { WIFI_STORAGE_FLASH = 0, WIFI_STORAGE_RAM } wifi_storage_t;

enum {
    WIFI_REASON_AUTH_FAIL               = 202,
    WIFI_REASON_ASSOC_LEAVE             = 8,
    WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT  = 15,
    WIFI_REASON_HANDSHAKE_TIMEOUT       = 204,
    WIFI_REASON_NO_AP_FOUND             = 201,
    WIFI_REASON_BEACON_TIMEOUT          = 200,
};
enum { WIFI_EVENT_STA_DISCONNECTED = 5, WIFI_EVENT_AP_STACONNECTED = 14, WIFI_EVENT_AP_STADISCONNECTED = 15 };

typedef struct { int unused; } wifi_init_config_t;
#define WIFI_INIT_CONFIG_DEFAULT() { 0 }

typedef struct {
    uint8_t          ssid[32];
    uint8_t          password[64];
    uint8_t          ssid_len;
    wifi_auth_mode_t authmode;
    uint8_t          max_connection;
} wifi_ap_config_t;

typedef struct {
    uint8_t ssid[32];
    uint8_t password[64];
    struct { wifi_auth_mode_t authmode; } threshold;
} wifi_sta_config_t;

typedef union {
    wifi_ap_config_t  ap;
    wifi_sta_config_t sta;
} wifi_config_t;

typedef struct { uint8_t reason; } wifi_event_sta_disconnected_t;
typedef struct { int8_t rssi; } wifi_ap_record_t;
typedef struct { uint8_t *ssid; } wifi_scan_config_t;

extern esp_err_t     g_stub_wifi_init_err;
extern esp_err_t     g_stub_wifi_set_mode_err;
extern esp_err_t     g_stub_wifi_connect_err;
extern esp_err_t     g_stub_wifi_scan_err;
extern esp_err_t     g_stub_wifi_ap_info_err;
extern uint16_t      g_stub_wifi_scan_found;
extern int8_t        g_stub_wifi_rssi;
extern wifi_mode_t   g_stub_wifi_mode;
extern wifi_config_t g_stub_wifi_sta_cfg;
extern wifi_config_t g_stub_wifi_ap_cfg;
extern int           g_stub_wifi_connect_calls;
extern int           g_stub_wifi_disconnect_calls;
extern bool          g_stub_wifi_storage_ram;

void stub_wifi_reset(void);   // also resets the esp_event, esp_netif and mdns stubs

esp_err_t esp_wifi_init(const wifi_init_config_t *cfg);
esp_err_t esp_wifi_set_storage(wifi_storage_t storage);
esp_err_t esp_wifi_set_mode(wifi_mode_t mode);
esp_err_t esp_wifi_set_config(wifi_interface_t iface, wifi_config_t *cfg);
esp_err_t esp_wifi_start(void);
esp_err_t esp_wifi_connect(void);
esp_err_t esp_wifi_disconnect(void);
esp_err_t esp_wifi_scan_start(const wifi_scan_config_t *cfg, bool block);
esp_err_t esp_wifi_scan_get_ap_num(uint16_t *number);
esp_err_t esp_wifi_clear_ap_list(void);
esp_err_t esp_wifi_sta_get_ap_info(wifi_ap_record_t *info);

#endif
