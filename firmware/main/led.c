#include "led.h"

#include <stdbool.h>

#include <driver/gpio.h>
#include <driver/ledc.h>
#include <esp_check.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <sdkconfig.h>

#include "pins.h"

#define TICK_MS              10
#define TASK_NAME            "led"
#define TASK_STACK           2560
#define TASK_PRIO            3
#define LEDC_MODE            LEDC_LOW_SPEED_MODE
#define LEDC_TIMER           LEDC_TIMER_0
#define LEDC_CHANNEL         LEDC_CHANNEL_0
#define LEDC_FREQ_HZ         5000
#define LEDC_RES_BITS        LEDC_TIMER_8_BIT
#define LEDC_DUTY_FULL       (1U << LEDC_RES_BITS)   // 256 = true 100% on 8-bit timer
#define BRIGHTNESS_MAX       255u

#define SLOW_HALF_TICKS      50    // 500 ms on / 500 ms off
#define FAST_HALF_TICKS      10    // 100 ms on / 100 ms off
#define BREATHE_HALF_TICKS   100   // 1 s ramp each way
#define BREATHE_PERIOD_TICKS (2 * BREATHE_HALF_TICKS)

#define DOUBLE_BLINK_ON_TICKS     8    // 80 ms per blip
#define DOUBLE_BLINK_GAP_TICKS    12   // 120 ms between the pair
#define DOUBLE_BLINK_REST_TICKS   60   // 600 ms pause after the pair
#define DOUBLE_BLINK_PAIR_TICKS   (2 * DOUBLE_BLINK_ON_TICKS + DOUBLE_BLINK_GAP_TICKS)
#define DOUBLE_BLINK_PERIOD_TICKS (DOUBLE_BLINK_PAIR_TICKS + DOUBLE_BLINK_REST_TICKS)

#if CONFIG_APP_LED_ACTIVE_HIGH
#define LED_OUTPUT_INVERT 0       // GPIO HIGH lights the LED; duty == brightness directly
#else
#define LED_OUTPUT_INVERT 1       // GPIO LOW lights the LED (sink); invert so duty == brightness
#endif

static const char *TAG = "led";

static volatile led_pattern_t s_pattern;   // resolved target: written by the setters, read by the tick
static led_pattern_t          s_applied;   // owned by the tick
static uint16_t               s_tick;
static int                    s_last_brightness = -1;   // -1 forces the next apply (init / pattern switch)

// Indicator inputs. Single-core C3, so the setters and resolve() see each other's writes without a lock.
static bool      s_fault;
static bool      s_ota;
static bool      s_pairing;
static bool      s_connected;
static led_arm_t s_armed;

static void apply(uint8_t brightness) {
    uint32_t duty = (brightness == BRIGHTNESS_MAX) ? LEDC_DUTY_FULL : brightness;
    esp_err_t err = ledc_set_duty(LEDC_MODE, LEDC_CHANNEL, duty);
    if (err == ESP_OK) err = ledc_update_duty(LEDC_MODE, LEDC_CHANNEL);
    if (err != ESP_OK) ESP_LOGW(TAG, "ledc: %s", esp_err_to_name(err));
}

static uint8_t breathe_brightness(uint16_t tick) {
    uint16_t phase = tick % BREATHE_PERIOD_TICKS;
    uint16_t ramp  = (phase < BREATHE_HALF_TICKS) ? phase : (BREATHE_PERIOD_TICKS - phase);
    return (uint8_t)((uint32_t)ramp * BRIGHTNESS_MAX / BREATHE_HALF_TICKS);
}

static uint8_t double_blink_brightness(uint16_t tick) {
    uint16_t phase = tick % DOUBLE_BLINK_PERIOD_TICKS;
    bool lit = phase < DOUBLE_BLINK_ON_TICKS
            || (phase >= DOUBLE_BLINK_ON_TICKS + DOUBLE_BLINK_GAP_TICKS && phase < DOUBLE_BLINK_PAIR_TICKS);
    return lit ? BRIGHTNESS_MAX : 0;
}

static void (*s_observer)(led_pattern_t);   // called from whichever task changed an input; no lock (single-core)

static void set_pattern(led_pattern_t pattern) {
    if (pattern == s_pattern) return;
    s_pattern = pattern;
    if (s_observer) s_observer(pattern);
}

// One priority chain governs the whole indicator: fault first, then live button-hold feedback (it must
// outrank a connect — the bug that hid here), then OTA, the pairing window, a connection, idle.
static led_pattern_t resolve(void) {
    if (s_fault)                    return LED_FAST_BLINK;
    if (s_armed == LED_ARM_FACTORY) return LED_SLOW_BLINK;
    if (s_armed == LED_ARM_PAIRING) return LED_BREATHE;
    if (s_ota)                      return LED_DOUBLE_BLINK;
    if (s_pairing)                  return LED_BREATHE;
    if (s_connected)                return LED_SOLID;
    return LED_OFF;
}

void led_set_fault(bool latched)  { s_fault = latched;  set_pattern(resolve()); }
void led_set_ota(bool active)     { s_ota = active;     set_pattern(resolve()); }
void led_set_pairing(bool open)   { s_pairing = open;   set_pattern(resolve()); }
void led_set_connected(bool any)  { s_connected = any;  set_pattern(resolve()); }
void led_set_armed(led_arm_t arm) { s_armed = arm;      set_pattern(resolve()); }

led_pattern_t led_current(void) { return s_pattern; }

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

void led_pattern_tick(void) {
    if (s_pattern != s_applied) {
        s_applied = s_pattern;
        // Breathe eases DOWN from full-on: seed the phase at its peak so a switch from SOLID doesn't
        // flash to black (breathe_brightness(0)==0) before ramping up.
        s_tick = (s_applied == LED_BREATHE) ? BREATHE_HALF_TICKS : 0;
        s_last_brightness = -1;   // re-apply on a pattern switch even if the value coincides
    }
    uint8_t brightness;
    switch (s_applied) {
    case LED_SOLID:        brightness = BRIGHTNESS_MAX; break;
    case LED_SLOW_BLINK:   brightness = (s_tick / SLOW_HALF_TICKS) & 1u ? 0 : BRIGHTNESS_MAX; break;
    case LED_FAST_BLINK:   brightness = (s_tick / FAST_HALF_TICKS) & 1u ? 0 : BRIGHTNESS_MAX; break;
    case LED_BREATHE:      brightness = breathe_brightness(s_tick); break;
    case LED_DOUBLE_BLINK: brightness = double_blink_brightness(s_tick); break;
    case LED_OFF:
    default:               brightness = 0; break;
    }
    if ((int)brightness != s_last_brightness) {   // skip redundant ledc writes (and the driver's per-write debug spam)
        apply(brightness);
        s_last_brightness = brightness;
    }
    s_tick++;
}

static void led_task(void *arg) {
    (void)arg;
    while (true) {
        led_pattern_tick();
        vTaskDelay(pdMS_TO_TICKS(TICK_MS));
    }
}

esp_err_t led_init(void) {
    s_pattern = LED_OFF;
    s_applied = LED_OFF;
    s_tick    = 0;
    s_last_brightness = -1;
    s_fault = s_ota = s_pairing = s_connected = false;
    s_armed = LED_ARM_NONE;

    ledc_timer_config_t timer = {
        .speed_mode      = LEDC_MODE,
        .duty_resolution = LEDC_RES_BITS,
        .timer_num       = LEDC_TIMER,
        .freq_hz         = LEDC_FREQ_HZ,
        .clk_cfg         = LEDC_USE_RC_FAST_CLK,
    };
    ESP_RETURN_ON_ERROR(ledc_timer_config(&timer), TAG, "ledc_timer_config");

    ledc_channel_config_t ch = {
        .gpio_num   = BOARD_LED,
        .speed_mode = LEDC_MODE,
        .channel    = LEDC_CHANNEL,
        .timer_sel  = LEDC_TIMER,
        .duty       = 0,
        .hpoint     = 0,
        .intr_type  = LEDC_INTR_DISABLE,
        .flags.output_invert = LED_OUTPUT_INVERT,
    };
    ESP_RETURN_ON_ERROR(ledc_channel_config(&ch), TAG, "ledc_channel_config");

#if !CONFIG_APP_LED_ACTIVE_HIGH
    // Active-low LED can pull low only; open-drain coexists with the BOOT pin (D9) and
    // lets the external pull-up (LED + R to 3V3) give the OFF level. Active-high needs push-pull.
    ESP_RETURN_ON_ERROR(gpio_od_enable(BOARD_LED), TAG, "gpio_od_enable");
#endif

#if CONFIG_APP_LED_ENABLE
    if (xTaskCreate(led_task, TASK_NAME, TASK_STACK, NULL, TASK_PRIO, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "init (enabled)");
#else
    ESP_LOGI(TAG, "init (disabled, LED idle)");
#endif
    return ESP_OK;
}
