#include "led.h"

led_pattern_t g_fake_led_pattern   = LED_OFF;
int           g_fake_led_set_calls = 0;

esp_err_t led_init(void) { return 0; }
void      led_pattern_tick(void) {}

void led_set_pattern(led_pattern_t pattern) {
    g_fake_led_set_calls++;
    g_fake_led_pattern = pattern;
}
