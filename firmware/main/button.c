#include "button.h"

#include <driver/gpio.h>
#include <esp_check.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <sdkconfig.h>

#include "button_sm.h"
#include "pins.h"
#include "timer_util.h"

#define POLL_MS      20
#define TASK_NAME    "button"
#define TASK_STACK   2560
#define TASK_PRIO    3

#if CONFIG_APP_BTN_ACTIVE_HIGH
#define BTN_PRESSED_LEVEL 1
#else
#define BTN_PRESSED_LEVEL 0
#endif

#if !CONFIG_APP_BTN_INTERNAL_PULL
#define BTN_PULL_UP   GPIO_PULLUP_DISABLE
#define BTN_PULL_DOWN GPIO_PULLDOWN_DISABLE
#elif CONFIG_APP_BTN_ACTIVE_HIGH
#define BTN_PULL_UP   GPIO_PULLUP_DISABLE
#define BTN_PULL_DOWN GPIO_PULLDOWN_ENABLE
#else
#define BTN_PULL_UP   GPIO_PULLUP_ENABLE
#define BTN_PULL_DOWN GPIO_PULLDOWN_DISABLE
#endif

static const char *TAG = "button";

static button_sm_t         s_sm;
static button_gesture_cb_t s_cb;

static uint32_t now_ms(void) {
    return (uint32_t)(esp_timer_get_time() / US_PER_MS);
}

static const char *gesture_name(button_gesture_t g) {
    switch (g) {
    case BTN_PRESS_START:   return "press-start";
    case BTN_SHORT:         return "short";
    case BTN_ARMED_PAIRING: return "armed-pairing";
    case BTN_ARMED_FACTORY: return "armed-factory";
    case BTN_PAIRING:       return "pairing";
    case BTN_FACTORY:       return "factory";
    default:                return "none";
    }
}

#if CONFIG_APP_DEBUG_HOOKS
static volatile int64_t s_inject_until_us;

void button_inject_hold(uint32_t ms) {
    s_inject_until_us = esp_timer_get_time() + (int64_t)(ms * US_PER_MS);
}

static bool inject_pressed(void) { return esp_timer_get_time() < s_inject_until_us; }
#else
static bool inject_pressed(void) { return false; }
#endif

static void button_task(void *arg) {
    (void)arg;
    while (true) {
        bool pressed = inject_pressed() || gpio_get_level(BOARD_BTN_USER) == BTN_PRESSED_LEVEL;
        button_gesture_t g = button_sm_feed(&s_sm, pressed, now_ms());
        if (g != BTN_NONE) {
            ESP_LOGI(TAG, "gesture %s", gesture_name(g));
            if (s_cb) s_cb(g);
        }
        vTaskDelay(pdMS_TO_TICKS(POLL_MS));
    }
}

esp_err_t button_init(void) {
    button_sm_reset(&s_sm);
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << BOARD_BTN_USER,
        .mode         = GPIO_MODE_INPUT,
        .pull_up_en   = BTN_PULL_UP,
        .pull_down_en = BTN_PULL_DOWN,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&cfg), TAG, "gpio_config");
    if (xTaskCreate(button_task, TASK_NAME, TASK_STACK, NULL, TASK_PRIO, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "init gpio=%d poll=%dms", BOARD_BTN_USER, POLL_MS);
    return ESP_OK;
}

void button_set_gesture_cb(button_gesture_cb_t cb) { s_cb = cb; }
