// esp_wifi, esp_netif, esp_event and mdns: record calls, inject errors.
#include <stdio.h>
#include <string.h>

#include "esp_event.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "mdns.h"

#define MAX_HANDLERS 4

esp_event_base_t const WIFI_EVENT = "WIFI_EVENT";
esp_event_base_t const IP_EVENT   = "IP_EVENT";

esp_err_t g_stub_event_loop_err, g_stub_event_register_err, g_stub_netif_init_err;
char      g_stub_netif_hostname[33];

esp_err_t     g_stub_wifi_init_err, g_stub_wifi_set_mode_err, g_stub_wifi_connect_err;
esp_err_t     g_stub_wifi_scan_err, g_stub_wifi_ap_info_err;
uint16_t      g_stub_wifi_scan_found;
int8_t        g_stub_wifi_rssi;
wifi_mode_t   g_stub_wifi_mode;
wifi_config_t g_stub_wifi_sta_cfg, g_stub_wifi_ap_cfg;
int           g_stub_wifi_connect_calls, g_stub_wifi_disconnect_calls;
bool          g_stub_wifi_storage_ram;

esp_err_t g_stub_mdns_err;
char      g_stub_mdns_hostname[33];
uint16_t  g_stub_mdns_port;
char      g_stub_mdns_txt[STUB_MDNS_TXT_MAX][2][33];
size_t    g_stub_mdns_txt_count;

static struct {
    esp_event_base_t    base;
    int32_t             id;
    esp_event_handler_t fn;
} s_handlers[MAX_HANDLERS];
static int s_handler_count;

void stub_wifi_reset(void) {
    g_stub_event_loop_err = g_stub_event_register_err = g_stub_netif_init_err = ESP_OK;
    g_stub_wifi_init_err = g_stub_wifi_set_mode_err = g_stub_wifi_connect_err = ESP_OK;
    g_stub_wifi_scan_err = g_stub_wifi_ap_info_err = g_stub_mdns_err = ESP_OK;
    g_stub_wifi_scan_found = 1;
    g_stub_wifi_rssi = 0;
    g_stub_wifi_mode = WIFI_MODE_NULL;
    memset(&g_stub_wifi_sta_cfg, 0, sizeof g_stub_wifi_sta_cfg);
    memset(&g_stub_wifi_ap_cfg, 0, sizeof g_stub_wifi_ap_cfg);
    g_stub_wifi_connect_calls = g_stub_wifi_disconnect_calls = 0;
    g_stub_wifi_storage_ram = false;
    g_stub_netif_hostname[0] = g_stub_mdns_hostname[0] = '\0';
    g_stub_mdns_port = 0;
    g_stub_mdns_txt_count = 0;
    s_handler_count = 0;
}

esp_err_t esp_event_loop_create_default(void) { return g_stub_event_loop_err; }

esp_err_t esp_event_handler_register(esp_event_base_t base, int32_t id, esp_event_handler_t fn, void *arg) {
    (void)arg;
    if (g_stub_event_register_err != ESP_OK) return g_stub_event_register_err;
    if (s_handler_count == MAX_HANDLERS) return ESP_ERR_NO_MEM;
    s_handlers[s_handler_count].base = base;
    s_handlers[s_handler_count].id = id;
    s_handlers[s_handler_count].fn = fn;
    s_handler_count++;
    return ESP_OK;
}

void stub_event_post(esp_event_base_t base, int32_t id, void *data) {
    for (int i = 0; i < s_handler_count; i++)
        if (s_handlers[i].base == base && s_handlers[i].id == id) s_handlers[i].fn(NULL, base, id, data);
}

static int s_netif_dummy;
esp_err_t    esp_netif_init(void) { return g_stub_netif_init_err; }
esp_netif_t *esp_netif_create_default_wifi_sta(void) { return (esp_netif_t *)&s_netif_dummy; }
esp_netif_t *esp_netif_create_default_wifi_ap(void) { return (esp_netif_t *)&s_netif_dummy; }
esp_err_t    esp_netif_set_hostname(esp_netif_t *netif, const char *hostname) {
    (void)netif;
    strncpy(g_stub_netif_hostname, hostname, sizeof g_stub_netif_hostname - 1);
    return ESP_OK;
}

uint32_t esp_ip4addr_aton(const char *addr) {
    unsigned a, b, c, d;
    if (sscanf(addr, "%u.%u.%u.%u", &a, &b, &c, &d) != 4) return 0;
    return a | (b << 8) | (c << 16) | (d << 24);
}

esp_err_t esp_wifi_init(const wifi_init_config_t *cfg) { (void)cfg; return g_stub_wifi_init_err; }

esp_err_t esp_wifi_set_storage(wifi_storage_t storage) {
    g_stub_wifi_storage_ram = storage == WIFI_STORAGE_RAM;
    return ESP_OK;
}

esp_err_t esp_wifi_set_mode(wifi_mode_t mode) {
    if (g_stub_wifi_set_mode_err != ESP_OK) return g_stub_wifi_set_mode_err;
    g_stub_wifi_mode = mode;
    return ESP_OK;
}

esp_err_t esp_wifi_set_config(wifi_interface_t iface, wifi_config_t *cfg) {
    *(iface == WIFI_IF_STA ? &g_stub_wifi_sta_cfg : &g_stub_wifi_ap_cfg) = *cfg;
    return ESP_OK;
}

esp_err_t esp_wifi_start(void) { return ESP_OK; }

esp_err_t esp_wifi_connect(void) {
    if (g_stub_wifi_connect_err != ESP_OK) return g_stub_wifi_connect_err;
    g_stub_wifi_connect_calls++;
    return ESP_OK;
}

esp_err_t esp_wifi_disconnect(void) { g_stub_wifi_disconnect_calls++; return ESP_OK; }

esp_err_t esp_wifi_scan_start(const wifi_scan_config_t *cfg, bool block) {
    (void)cfg; (void)block;
    return g_stub_wifi_scan_err;
}

esp_err_t esp_wifi_scan_get_ap_num(uint16_t *number) { *number = g_stub_wifi_scan_found; return ESP_OK; }
esp_err_t esp_wifi_clear_ap_list(void) { return ESP_OK; }

esp_err_t esp_wifi_sta_get_ap_info(wifi_ap_record_t *info) {
    info->rssi = g_stub_wifi_rssi;
    return g_stub_wifi_ap_info_err;
}

esp_err_t mdns_init(void) { return g_stub_mdns_err; }

esp_err_t mdns_hostname_set(const char *hostname) {
    strncpy(g_stub_mdns_hostname, hostname, sizeof g_stub_mdns_hostname - 1);
    return ESP_OK;
}

esp_err_t mdns_instance_name_set(const char *name) { (void)name; return ESP_OK; }

char      g_stub_mdns_name[64];
esp_err_t g_stub_mdns_txt_remove_err;

esp_err_t mdns_service_txt_item_set(const char *service, const char *proto, const char *key, const char *value) {
    (void)service; (void)proto; (void)key;
    strncpy(g_stub_mdns_name, value, sizeof g_stub_mdns_name - 1);
    return ESP_OK;
}

esp_err_t mdns_service_txt_item_remove(const char *service, const char *proto, const char *key) {
    (void)service; (void)proto; (void)key;
    g_stub_mdns_name[0] = '\0';
    return g_stub_mdns_txt_remove_err;
}

esp_err_t mdns_service_add(const char *instance, const char *service, const char *proto, uint16_t port,
                           mdns_txt_item_t txt[], size_t num_items) {
    (void)instance; (void)service; (void)proto;
    g_stub_mdns_port = port;
    g_stub_mdns_txt_count = num_items < STUB_MDNS_TXT_MAX ? num_items : STUB_MDNS_TXT_MAX;
    for (size_t i = 0; i < g_stub_mdns_txt_count; i++) {
        strncpy(g_stub_mdns_txt[i][0], txt[i].key, 32);
        strncpy(g_stub_mdns_txt[i][1], txt[i].value, 32);
    }
    return ESP_OK;
}
