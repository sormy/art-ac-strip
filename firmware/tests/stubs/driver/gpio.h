#ifndef _DRIVER_GPIO_H_
#define _DRIVER_GPIO_H_

#include <stdint.h>

#include "esp_err.h"

typedef int gpio_num_t;

typedef enum {
    GPIO_MODE_DISABLE   = 0,
    GPIO_MODE_INPUT     = 1,
    GPIO_MODE_OUTPUT    = 2,
    GPIO_MODE_OUTPUT_OD = 6,
} gpio_mode_t;

typedef enum { GPIO_PULLUP_DISABLE = 0, GPIO_PULLUP_ENABLE   = 1 } gpio_pullup_t;
typedef enum { GPIO_PULLDOWN_DISABLE = 0, GPIO_PULLDOWN_ENABLE = 1 } gpio_pulldown_t;
typedef enum { GPIO_INTR_DISABLE = 0 } gpio_int_type_t;

typedef struct {
    uint64_t        pin_bit_mask;
    gpio_mode_t     mode;
    gpio_pullup_t   pull_up_en;
    gpio_pulldown_t pull_down_en;
    gpio_int_type_t intr_type;
} gpio_config_t;

extern uint64_t  g_stub_gpio_high_mask;       // bit n set ⇒ pin n reads HIGH
extern uint64_t  g_stub_gpio_write_mask;      // bit n set ⇒ last write to pin n was HIGH
extern esp_err_t g_stub_gpio_set_level_err;

static inline esp_err_t gpio_config(const gpio_config_t *cfg) { (void)cfg; return ESP_OK; }

static inline int gpio_get_level(gpio_num_t pin) {
    return (g_stub_gpio_high_mask & (1ULL << pin)) ? 1 : 0;
}

static inline esp_err_t gpio_set_level(gpio_num_t pin, uint32_t v) {
    if (g_stub_gpio_set_level_err != ESP_OK) return g_stub_gpio_set_level_err;
    if (v) g_stub_gpio_write_mask |=  (1ULL << pin);
    else   g_stub_gpio_write_mask &= ~(1ULL << pin);
    return ESP_OK;
}

static inline esp_err_t gpio_od_enable(gpio_num_t pin) { (void)pin; return ESP_OK; }

#endif
