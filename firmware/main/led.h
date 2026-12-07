#pragma once

#include <stdbool.h>

#include <esp_err.h>

typedef enum {
    LED_OFF = 0,      // idle / advertising / unconnected
    LED_SOLID,        // client connected
    LED_SLOW_BLINK,   // factory-reset armed
    LED_FAST_BLINK,   // detected fault (latched)
    LED_BREATHE,      // pairing: window open, or held to pair
    LED_DOUBLE_BLINK, // OTA flash in progress
} led_pattern_t;

typedef enum {
    LED_LINK_BLE = 0,
    LED_LINK_WIFI,
} led_link_t;

typedef enum {
    LED_ARM_NONE = 0,   // not mid button-hold
    LED_ARM_PAIRING,    // held past the pairing threshold (release to pair)
    LED_ARM_FACTORY,    // held past the factory threshold (release to factory-reset)
} led_arm_t;

esp_err_t led_init(void);                 // configure LED GPIO; spawn tick task when enabled

// Indicator inputs — led.c owns the priority and renders the winner; callers never pick a pattern.
void led_set_fault(bool latched);
void led_set_ota(led_link_t link, bool active);       // DOUBLE_BLINK while any link is flashing
void led_set_pairing(bool window_open);
void led_set_connected(led_link_t link, bool up);   // SOLID while any link is up
void led_set_armed(led_arm_t arm);

led_pattern_t led_current(void);          // the pattern now showing — for the debug observable / tests
const char   *led_pattern_name(led_pattern_t p);            // stable token ("BREATHE") for the debug observable
void          led_set_observer(void (*cb)(led_pattern_t));  // fires on every resolved-pattern change
void          led_pattern_tick(void);     // advance the active pattern one step
