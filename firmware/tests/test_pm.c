#include "tinytest.h"
#include "pm.h"
#include "esp_pm.h"

extern esp_err_t        g_stub_esp_pm_configure_err;
extern esp_pm_config_t  g_stub_esp_pm_last_cfg;
extern int              g_stub_esp_pm_configure_calls;

static void reset_world(void) {
    g_stub_esp_pm_configure_err   = ESP_OK;
    g_stub_esp_pm_configure_calls = 0;
    g_stub_esp_pm_last_cfg        = (esp_pm_config_t){0};
}

#if CONFIG_PM_ENABLE
static void test_init_configures_pm_with_light_sleep(void) {
    reset_world();
    TT_ASSERT_EQ(pm_init(), ESP_OK);
    TT_ASSERT_EQ(g_stub_esp_pm_configure_calls, 1);
    TT_ASSERT(g_stub_esp_pm_last_cfg.light_sleep_enable);
    TT_ASSERT(g_stub_esp_pm_last_cfg.max_freq_mhz > g_stub_esp_pm_last_cfg.min_freq_mhz);
}

static void test_init_propagates_pm_configure_error(void) {
    reset_world();
    g_stub_esp_pm_configure_err = ESP_FAIL;
    TT_ASSERT_EQ(pm_init(), ESP_FAIL);
}

TT_MAIN(
    TT_RUN(test_init_configures_pm_with_light_sleep);
    TT_RUN(test_init_propagates_pm_configure_error);
)
#else
static void test_init_is_a_noop_when_pm_disabled(void) {
    reset_world();
    TT_ASSERT_EQ(pm_init(), ESP_OK);
    TT_ASSERT_EQ(g_stub_esp_pm_configure_calls, 0);
}

TT_MAIN(
    TT_RUN(test_init_is_a_noop_when_pm_disabled);
)
#endif
