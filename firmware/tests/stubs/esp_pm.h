#ifndef __ESP_PM_H__
#define __ESP_PM_H__

#include <stdbool.h>

#include "esp_err.h"

typedef struct {
    int  max_freq_mhz;
    int  min_freq_mhz;
    bool light_sleep_enable;
} esp_pm_config_t;

extern esp_err_t        g_stub_esp_pm_configure_err;
extern esp_pm_config_t  g_stub_esp_pm_last_cfg;
extern int              g_stub_esp_pm_configure_calls;

static inline esp_err_t esp_pm_configure(const void *cfg) {
    g_stub_esp_pm_configure_calls++;
    g_stub_esp_pm_last_cfg = *(const esp_pm_config_t *)cfg;
    return g_stub_esp_pm_configure_err;
}

#endif
