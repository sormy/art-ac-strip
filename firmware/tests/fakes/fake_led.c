#include "led.h"

// Mirrors led.c's resolver so callers' end-to-end LED assertions (g_fake_led_pattern) stay meaningful
// without pulling in the LEDC driver. The real resolver is locked by test_led.c; keep these in step.
led_pattern_t g_fake_led_pattern = LED_OFF;

static bool      s_fault, s_ota, s_pairing, s_connected;
static led_arm_t s_armed;

static led_pattern_t resolve(void) {
    if (s_fault)                    return LED_FAST_BLINK;
    if (s_armed == LED_ARM_FACTORY) return LED_SLOW_BLINK;
    if (s_armed == LED_ARM_PAIRING) return LED_BREATHE;
    if (s_ota)                      return LED_DOUBLE_BLINK;
    if (s_pairing)                  return LED_BREATHE;
    if (s_connected)                return LED_SOLID;
    return LED_OFF;
}

void fake_led_reset(void) {
    s_fault = s_ota = s_pairing = s_connected = false;
    s_armed = LED_ARM_NONE;
    g_fake_led_pattern = LED_OFF;
}

esp_err_t led_init(void) { return 0; }
void      led_pattern_tick(void) {}

void led_set_fault(bool latched)  { s_fault = latched;  g_fake_led_pattern = resolve(); }
void led_set_ota(bool active)     { s_ota = active;     g_fake_led_pattern = resolve(); }
void led_set_pairing(bool open)   { s_pairing = open;   g_fake_led_pattern = resolve(); }
void led_set_connected(bool any)  { s_connected = any;  g_fake_led_pattern = resolve(); }
void led_set_armed(led_arm_t arm) { s_armed = arm;      g_fake_led_pattern = resolve(); }

led_pattern_t led_current(void) { return g_fake_led_pattern; }
