#ifndef _ESP_TIMER_H_
#define _ESP_TIMER_H_

#include <stdint.h>

#include "esp_err.h"

extern int64_t g_stub_esp_timer_us;
static inline int64_t esp_timer_get_time(void) { return g_stub_esp_timer_us; }

typedef void (*esp_timer_cb_t)(void *arg);
typedef void *esp_timer_handle_t;

typedef struct {
    esp_timer_cb_t callback;
    void          *arg;
    const char    *name;
} esp_timer_create_args_t;

// Captured by esp_timer_create so tests can fire the one-shot manually.
extern esp_timer_cb_t g_stub_esp_timer_cb;
extern void          *g_stub_esp_timer_arg;
extern int            g_stub_esp_timer_start_calls;
extern int            g_stub_esp_timer_stop_calls;

esp_err_t esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out);
esp_err_t esp_timer_start_once(esp_timer_handle_t h, uint64_t timeout_us);
esp_err_t esp_timer_stop(esp_timer_handle_t h);

#endif
