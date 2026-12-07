#ifndef ESP_MDNS_H_
#define ESP_MDNS_H_

#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

typedef struct {
    const char *key;
    const char *value;
} mdns_txt_item_t;

#define STUB_MDNS_TXT_MAX 8

extern esp_err_t       g_stub_mdns_err;
extern char            g_stub_mdns_hostname[33];
extern uint16_t        g_stub_mdns_port;
extern char            g_stub_mdns_txt[STUB_MDNS_TXT_MAX][2][33];   // copied key/value pairs
extern size_t          g_stub_mdns_txt_count;

esp_err_t mdns_init(void);
esp_err_t mdns_hostname_set(const char *hostname);
esp_err_t mdns_instance_name_set(const char *name);
extern char      g_stub_mdns_name[64];
extern esp_err_t g_stub_mdns_txt_remove_err;
esp_err_t mdns_service_txt_item_set(const char *service, const char *proto, const char *key, const char *value);
esp_err_t mdns_service_txt_item_remove(const char *service, const char *proto, const char *key);
esp_err_t mdns_service_add(const char *instance, const char *service, const char *proto, uint16_t port,
                           mdns_txt_item_t txt[], size_t num_items);

#endif
