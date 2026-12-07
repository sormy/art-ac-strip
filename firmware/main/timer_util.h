#pragma once

#include <stdint.h>

#include <esp_err.h>
#include <esp_timer.h>

#define US_PER_MS  1000ull
#define US_PER_SEC 1000000ull

static inline esp_err_t timer_create_named(esp_timer_cb_t cb, const char *name, esp_timer_handle_t *out) {
    const esp_timer_create_args_t args = { .callback = cb, .name = name };
    return esp_timer_create(&args, out);
}

static inline esp_err_t timer_start_once_ms(esp_timer_handle_t timer, uint64_t ms) {
    return esp_timer_start_once(timer, ms * US_PER_MS);
}

static inline esp_err_t timer_start_periodic_ms(esp_timer_handle_t timer, uint64_t ms) {
    return esp_timer_start_periodic(timer, ms * US_PER_MS);
}
