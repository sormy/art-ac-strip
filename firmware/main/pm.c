#include "pm.h"

#include <esp_log.h>
#include <esp_pm.h>
#include <sdkconfig.h>

#define MAX_FREQ_MHZ  160   // DFS scales down at idle; capping doesn't save idle power
#define MIN_FREQ_MHZ  10    // = XTAL/4; the lowest valid C3 CPU freq

static const char *TAG = "pm";

esp_err_t pm_init(void) {
#if CONFIG_PM_ENABLE
    esp_pm_config_t cfg = {
        .max_freq_mhz       = MAX_FREQ_MHZ,
        .min_freq_mhz       = MIN_FREQ_MHZ,
        .light_sleep_enable = true,
    };
    esp_err_t err = esp_pm_configure(&cfg);
    if (err == ESP_OK) {
        ESP_LOGI(TAG, "max=%dMHz min=%dMHz light_sleep=on", MAX_FREQ_MHZ, MIN_FREQ_MHZ);
    }
    return err;
#else
    ESP_LOGI(TAG, "disabled");
    return ESP_OK;
#endif
}
