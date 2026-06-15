#pragma once

#include <esp_err.h>

typedef enum {
    LED_OFF = 0,      // idle / advertising / unconnected
    LED_SOLID,        // client connected
    LED_SLOW_BLINK,   // factory-reset armed
    LED_FAST_BLINK,   // detected fault (latched)
    LED_BREATHE,      // pairing window open
    LED_DOUBLE_BLINK, // OTA flash in progress
} led_pattern_t;

esp_err_t led_init(void);                 // configure LED GPIO; spawn tick task when enabled
void      led_set_pattern(led_pattern_t pattern);
void      led_pattern_tick(void);         // advance the active pattern one step
