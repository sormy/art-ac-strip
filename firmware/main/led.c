#include "led.h"

#include <stdbool.h>

#include <driver/gpio.h>
#include <driver/ledc.h>
#include <esp_check.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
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

static SemaphoreHandle_t      s_mux;       // guards s_pattern + the indicator inputs across tasks/cores
static led_pattern_t          s_pattern;   // resolved target (guarded by s_mux)
static led_pattern_t          s_applied;   // owned by the tick task
static uint16_t               s_tick;      // owned by the tick task
static int                    s_last_brightness = -1;   // -1 forces the next apply (init / pattern switch)

// Indicator inputs, all guarded by s_mux — the setters run on different tasks (and cores on a dual-core part).
static bool      s_fault;
static uint8_t   s_ota;       // bit per led_link_t
static bool      s_pairing;
static uint8_t   s_links;     // bit per led_link_t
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

static void (*s_observer)(led_pattern_t);   // set at init; snapshotted under the lock, emitted after release

// One priority chain governs the whole indicator: fault first, then live button-hold feedback (it must
// outrank a connect — the bug that hid here), then OTA, the pairing window, a connection, idle.
static led_pattern_t resolve(void) {
    if (s_fault)                    return LED_FAST_BLINK;
    if (s_armed == LED_ARM_FACTORY) return LED_SLOW_BLINK;
    if (s_armed == LED_ARM_PAIRING) return LED_BREATHE;
    if (s_ota)                      return LED_DOUBLE_BLINK;
    if (s_pairing)                  return LED_BREATHE;
    if (s_links)                    return LED_SOLID;
    return LED_OFF;
}

// Caller holds s_mux. Recompute + publish the indicator, then RELEASE the lock and emit any change to
// the observer — it fans out to BLE and the LAN, and a module mutex must never be held across either
// (deadlock). The shared tail of every setter.
static void republish_and_release(void) {
    led_pattern_t p = resolve();
    bool changed = (p != s_pattern);
    s_pattern = p;
    void (*obs)(led_pattern_t) = s_observer;   // snapshot under the lock; call it after releasing
    xSemaphoreGive(s_mux);
    if (changed && obs) obs(p);
}

static uint8_t with_link(uint8_t bits, led_link_t link, bool on) {
    return on ? (uint8_t)(bits | (1u << link)) : (uint8_t)(bits & ~(1u << link));
}

void led_set_fault(bool latched)  { xSemaphoreTake(s_mux, portMAX_DELAY); s_fault = latched;  republish_and_release(); }
void led_set_ota(led_link_t link, bool active) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    s_ota = with_link(s_ota, link, active);
    republish_and_release();
}
void led_set_pairing(bool open)   { xSemaphoreTake(s_mux, portMAX_DELAY); s_pairing = open;   republish_and_release(); }
void led_set_connected(led_link_t link, bool up) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    s_links = with_link(s_links, link, up);
    republish_and_release();
}
void led_set_armed(led_arm_t arm) { xSemaphoreTake(s_mux, portMAX_DELAY); s_armed = arm;      republish_and_release(); }

led_pattern_t led_current(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    led_pattern_t p = s_pattern;
    xSemaphoreGive(s_mux);
    return p;
}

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

void led_set_observer(void (*cb)(led_pattern_t)) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    s_observer = cb;
    xSemaphoreGive(s_mux);
}

void led_pattern_tick(void) {
    xSemaphoreTake(s_mux, portMAX_DELAY);
    led_pattern_t pattern = s_pattern;   // snapshot; the rest works off tick-owned state
    xSemaphoreGive(s_mux);
    if (pattern != s_applied) {
        s_applied = pattern;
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
    if (s_mux == NULL) {   // idempotent: don't leak the mutex if init runs twice (tests reinit)
        s_mux = xSemaphoreCreateMutex();
        if (s_mux == NULL) return ESP_ERR_NO_MEM;
    }
    s_pattern = LED_OFF;
    s_applied = LED_OFF;
    s_tick    = 0;
    s_last_brightness = -1;
    s_fault = s_pairing = false;
    s_ota = s_links = 0;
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
