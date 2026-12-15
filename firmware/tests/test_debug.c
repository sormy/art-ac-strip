#include <string.h>

#include "tinytest.h"

#include "debug.h"
#include "esp_timer.h"
#include "led.h"
#include "pairing.h"

void fake_led_reset(void);
bool stub_esp_timer_fire(const char *name);

extern int       g_fake_button_inject_calls;
extern uint32_t  g_fake_button_inject_ms;
extern int       g_fake_config_factory_reset_calls;
extern esp_err_t g_fake_config_factory_reset_ret;
extern int       g_stub_esp_restart_calls;

static int g_changes;
static void count_change(void) { g_changes++; }

static void setup(void) {
    fake_led_reset();
    g_fake_button_inject_calls = 0;
    g_fake_button_inject_ms = 0;
    g_fake_config_factory_reset_calls = 0;
    g_fake_config_factory_reset_ret = ESP_OK;
    g_stub_esp_restart_calls = 0;
    g_stub_esp_timer_create_err = ESP_OK;
    g_stub_esp_timer_once_err = ESP_OK;
    g_changes = 0;
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT(debug_add_observer(count_change));
}

static void test_button_injects_a_hold(void) {
    setup();
    TT_ASSERT_EQ(debug_command("button 1500"), ESP_OK);
    TT_ASSERT_EQ(g_fake_button_inject_calls, 1);
    TT_ASSERT_EQ(g_fake_button_inject_ms, 1500u);
}

static void test_pending_action_is_not_replaced(void) {
    setup();
    TT_ASSERT_EQ(debug_command("factory"), ESP_OK);
    TT_ASSERT_EQ(debug_command("reboot"), ESP_ERR_INVALID_STATE);
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_fake_config_factory_reset_calls, 1);   // still the factory reset
}

static void test_rejects_bad_commands(void) {
    const char *bad[] = { "explode", "button", "button 0", "button 60001", "button 5x", "reboot now", "" };
    setup();
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++)
        TT_ASSERT_EQ(debug_command(bad[i]), ESP_ERR_INVALID_ARG);   // reject, don't clamp
    TT_ASSERT_EQ(g_fake_button_inject_calls, 0);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);
}

static void test_reboot_waits_for_the_reply(void) {
    setup();
    TT_ASSERT_EQ(debug_command("reboot"), ESP_OK);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
    TT_ASSERT_EQ(g_fake_config_factory_reset_calls, 0);
}

static void test_factory_wipes_then_reboots(void) {
    setup();
    TT_ASSERT_EQ(debug_command("factory"), ESP_OK);
    TT_ASSERT_EQ(g_fake_config_factory_reset_calls, 0);   // off the caller's task
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_fake_config_factory_reset_calls, 1);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
}

static void test_factory_reboots_even_when_the_wipe_fails(void) {
    setup();
    g_fake_config_factory_reset_ret = ESP_FAIL;
    TT_ASSERT_EQ(debug_command("factory"), ESP_OK);
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
}

static void test_observers_see_window_and_led_changes(void) {
    setup();
    pairing_open();
    TT_ASSERT(g_changes >= 1);
    int seen = g_changes;
    led_set_armed(LED_ARM_FACTORY);   // an LED change with the window untouched
    TT_ASSERT_EQ(g_changes, seen + 1);
}

static void test_observer_list_full(void) {
    setup();
    for (int i = 1; i < DEBUG_MAX_OBSERVERS; i++) TT_ASSERT(debug_add_observer(count_change));
    TT_ASSERT(!debug_add_observer(count_change));
}

static void test_init_fails_without_a_timer(void) {
    setup();
    g_stub_esp_timer_create_err = ESP_FAIL;
    TT_ASSERT_EQ(debug_init(), ESP_FAIL);
    g_stub_esp_timer_create_err = ESP_OK;
}

static void test_heap_logged_periodically(void) {
    setup();
    TT_ASSERT(stub_esp_timer_fire("debug_heap"));
}

static void test_init_fails_when_pairing_observers_are_full(void) {
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    for (int i = 0; i < PAIRING_MAX_OBSERVERS; i++) TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_ERR_NO_MEM);
}

TT_MAIN({
    TT_RUN(test_button_injects_a_hold);
    TT_RUN(test_pending_action_is_not_replaced);
    TT_RUN(test_rejects_bad_commands);
    TT_RUN(test_reboot_waits_for_the_reply);
    TT_RUN(test_factory_wipes_then_reboots);
    TT_RUN(test_factory_reboots_even_when_the_wipe_fails);
    TT_RUN(test_observers_see_window_and_led_changes);
    TT_RUN(test_observer_list_full);
    TT_RUN(test_init_fails_without_a_timer);
    TT_RUN(test_heap_logged_periodically);
    TT_RUN(test_init_fails_when_pairing_observers_are_full);
})
