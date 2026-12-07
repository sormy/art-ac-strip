#ifndef ESP_EVENT_H_
#define ESP_EVENT_H_

#include <stdint.h>

#include "esp_err.h"

typedef const char *esp_event_base_t;
typedef void (*esp_event_handler_t)(void *arg, esp_event_base_t base, int32_t id, void *data);

extern esp_event_base_t const WIFI_EVENT;
extern esp_event_base_t const IP_EVENT;

extern esp_err_t g_stub_event_loop_err;
extern esp_err_t g_stub_event_register_err;

esp_err_t esp_event_loop_create_default(void);
esp_err_t esp_event_handler_register(esp_event_base_t base, int32_t id, esp_event_handler_t handler, void *arg);

// Delivers an event to every handler registered for (base, id).
void stub_event_post(esp_event_base_t base, int32_t id, void *data);

#endif
