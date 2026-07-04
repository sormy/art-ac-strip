#include "led.h"

#include <stddef.h>

// Mirrors led.c's resolver so callers' end-to-end LED assertions (g_fake_led_pattern) stay meaningful
// without pulling in the LEDC driver. The real resolver is locked by test_led.c; keep these in step.
led_pattern_t g_fake_led_pattern = LED_OFF;

static bool      s_fault, s_ota, s_pairing, s_connected;
static led_arm_t s_armed;
static void      (*s_observer)(led_pattern_t);

static led_pattern_t resolve(void) {
    if (s_fault)                    return LED_FAST_BLINK;
    if (s_armed == LED_ARM_FACTORY) return LED_SLOW_BLINK;
    if (s_armed == LED_ARM_PAIRING) return LED_BREATHE;
    if (s_ota)                      return LED_DOUBLE_BLINK;
    if (s_pairing)                  return LED_BREATHE;
    if (s_connected)                return LED_SOLID;
    return LED_OFF;
}

static void apply(void) {
    led_pattern_t p = resolve();
    if (p == g_fake_led_pattern) return;
    g_fake_led_pattern = p;
    if (s_observer) s_observer(p);
}

void fake_led_reset(void) {
    s_fault = s_ota = s_pairing = s_connected = false;
    s_armed = LED_ARM_NONE;
    g_fake_led_pattern = LED_OFF;
    s_observer = NULL;
}

esp_err_t led_init(void) { return 0; }
void      led_pattern_tick(void) {}

void led_set_fault(bool latched)  { s_fault = latched;  apply(); }
void led_set_ota(bool active)     { s_ota = active;     apply(); }
void led_set_pairing(bool open)   { s_pairing = open;   apply(); }
void led_set_connected(bool any)  { s_connected = any;  apply(); }
void led_set_armed(led_arm_t arm) { s_armed = arm;      apply(); }

led_pattern_t led_current(void) { return g_fake_led_pattern; }

const char *led_pattern_name(led_pattern_t p) {
    switch (p) {
    case LED_SOLID:        return "SOLID";
    case LED_SLOW_BLINK:   return "BLINK_SLOW";
    case LED_FAST_BLINK:   return "BLINK_FAST";
    case LED_BREATHE:      return "BREATHE";
    case LED_DOUBLE_BLINK: return "DOUBLE_BLINK";
    case LED_OFF:
    default:               return "OFF";
    }
}

void led_set_observer(void (*cb)(led_pattern_t)) { s_observer = cb; }
