#ifndef _DRIVER_LEDC_H_
#define _DRIVER_LEDC_H_

#include <stdint.h>

#include "esp_err.h"

typedef enum { LEDC_LOW_SPEED_MODE = 0 } ledc_mode_t;
typedef enum { LEDC_TIMER_0 = 0 }        ledc_timer_t;
typedef enum {
    LEDC_CHANNEL_0 = 0, LEDC_CHANNEL_1, LEDC_CHANNEL_2,
    LEDC_CHANNEL_MAX = 8,
} ledc_channel_t;
typedef enum { LEDC_TIMER_8_BIT = 8 }     ledc_timer_bit_t;
typedef enum { LEDC_USE_RC_FAST_CLK = 0 } ledc_clk_cfg_t;
typedef enum { LEDC_INTR_DISABLE = 0 }    ledc_intr_type_t;

typedef struct {
    ledc_mode_t      speed_mode;
    ledc_timer_bit_t duty_resolution;
    ledc_timer_t     timer_num;
    uint32_t         freq_hz;
    ledc_clk_cfg_t   clk_cfg;
} ledc_timer_config_t;

typedef struct {
    int              gpio_num;
    ledc_mode_t      speed_mode;
    ledc_channel_t   channel;
    ledc_timer_t     timer_sel;
    uint32_t         duty;
    int              hpoint;
    ledc_intr_type_t intr_type;
    struct { uint32_t output_invert; } flags;
} ledc_channel_config_t;

extern esp_err_t g_stub_ledc_timer_config_err;
extern esp_err_t g_stub_ledc_channel_config_err;
extern esp_err_t g_stub_ledc_set_duty_err;
extern uint32_t  g_stub_ledc_duty[LEDC_CHANNEL_MAX];

static inline esp_err_t ledc_timer_config(const ledc_timer_config_t *cfg) {
    (void)cfg; return g_stub_ledc_timer_config_err;
}
static inline esp_err_t ledc_channel_config(const ledc_channel_config_t *cfg) {
    (void)cfg; return g_stub_ledc_channel_config_err;
}
static inline esp_err_t ledc_set_duty(ledc_mode_t mode, ledc_channel_t ch, uint32_t duty) {
    (void)mode;
    if (g_stub_ledc_set_duty_err != ESP_OK) return g_stub_ledc_set_duty_err;
    g_stub_ledc_duty[ch] = duty;
    return ESP_OK;
}
static inline esp_err_t ledc_update_duty(ledc_mode_t mode, ledc_channel_t ch) {
    (void)mode; (void)ch; return ESP_OK;
}

#endif
