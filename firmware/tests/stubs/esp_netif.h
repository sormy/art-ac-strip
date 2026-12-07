#ifndef _ESP_NETIF_H_
#define _ESP_NETIF_H_

#include <stdint.h>

#include "esp_err.h"
#include "esp_event.h"

typedef struct esp_netif_obj esp_netif_t;
typedef struct { uint32_t addr; } esp_ip4_addr_t;
typedef struct { esp_ip4_addr_t ip, netmask, gw; } esp_netif_ip_info_t;
typedef struct { esp_netif_ip_info_t ip_info; } ip_event_got_ip_t;

enum { IP_EVENT_STA_GOT_IP = 0 };

#define IPSTR "%u.%u.%u.%u"
#define IP2STR(a) (unsigned)((a)->addr & 0xff), (unsigned)(((a)->addr >> 8) & 0xff), \
                  (unsigned)(((a)->addr >> 16) & 0xff), (unsigned)(((a)->addr >> 24) & 0xff)

extern esp_err_t g_stub_netif_init_err;
extern char      g_stub_netif_hostname[33];

esp_err_t    esp_netif_init(void);
esp_netif_t *esp_netif_create_default_wifi_sta(void);
esp_netif_t *esp_netif_create_default_wifi_ap(void);
esp_err_t    esp_netif_set_hostname(esp_netif_t *netif, const char *hostname);
uint32_t     esp_ip4addr_aton(const char *addr);   // network byte order

#endif
