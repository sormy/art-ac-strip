#include "tinytest.h"
#include "button.h"
#include "button_sm.h"
#include "pins.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern uint64_t g_stub_gpio_high_mask;
extern int64_t  g_stub_esp_timer_us;
extern int      g_stub_xtaskcreate_fail;
extern void     stub_run_last_task_iterations(int n);

static button_gesture_t g_last_gesture;
static int              g_gesture_calls;
static int              g_armed_pairing_seen;
static int              g_armed_factory_seen;

static void on_gesture(button_gesture_t g) {
    g_last_gesture = g;
    g_gesture_calls++;
    if (g == BTN_ARMED_PAIRING) g_armed_pairing_seen++;
    if (g == BTN_ARMED_FACTORY) g_armed_factory_seen++;
}

static void set_pressed(bool pressed) {
    if (pressed) g_stub_gpio_high_mask &= ~(1ULL << BOARD_BTN_USER);   // active-low
    else         g_stub_gpio_high_mask |=  (1ULL << BOARD_BTN_USER);
}
static void set_time_ms(uint32_t ms) { g_stub_esp_timer_us = (int64_t)ms * 1000; }

static void reset_world(void) {
    g_stub_xtaskcreate_fail = 0;
    button_inject_hold(0);   // clear any injected hold from a previous test
    g_last_gesture = BTN_NONE;
    g_gesture_calls = 0;
    g_armed_pairing_seen = 0;
    g_armed_factory_seen = 0;
    set_pressed(false);
    set_time_ms(0);
    button_set_gesture_cb(on_gesture);
    TT_ASSERT_EQ(button_init(), ESP_OK);
}

static void test_init_fails_when_task_create_fails(void) {
    g_stub_xtaskcreate_fail = 1;
    TT_ASSERT_EQ(button_init(), ESP_ERR_NO_MEM);
}

static void test_quick_tap_emits_short_press(void) {
    reset_world();
    set_pressed(true);  set_time_ms(0);    stub_run_last_task_iterations(2);
    set_pressed(false); set_time_ms(300);  stub_run_last_task_iterations(2);
    TT_ASSERT_EQ(g_last_gesture, BTN_SHORT);
    TT_ASSERT_EQ(g_armed_pairing_seen, 0);   // no live indicator below the pairing threshold
}

static void test_medium_hold_arms_then_release_emits_pairing(void) {
    reset_world();
    set_pressed(true);  set_time_ms(0);    stub_run_last_task_iterations(2);
    set_pressed(true);  set_time_ms(2000); stub_run_last_task_iterations(1);   // crosses pairing
    TT_ASSERT_EQ(g_last_gesture, BTN_ARMED_PAIRING);                           // breathes before release
    set_pressed(false); set_time_ms(3000); stub_run_last_task_iterations(2);
    TT_ASSERT_EQ(g_last_gesture, BTN_PAIRING);
}

static void test_long_hold_arms_factory_then_release_emits_factory(void) {
    reset_world();
    set_pressed(true); set_time_ms(0);      stub_run_last_task_iterations(2);
    set_pressed(true); set_time_ms(2000);   stub_run_last_task_iterations(1);  // pairing armed
    set_pressed(true); set_time_ms(10000);  stub_run_last_task_iterations(1);  // factory armed
    TT_ASSERT_EQ(g_last_gesture, BTN_ARMED_FACTORY);                           // blinks before release
    set_pressed(false); set_time_ms(10100); stub_run_last_task_iterations(2);
    TT_ASSERT_EQ(g_last_gesture, BTN_FACTORY);                                 // executes on release
    TT_ASSERT_EQ(g_armed_factory_seen, 1);
}

static void test_press_emits_press_start_to_disarm(void) {
    reset_world();
    set_pressed(true); set_time_ms(0); stub_run_last_task_iterations(2);
    TT_ASSERT_EQ(g_last_gesture, BTN_PRESS_START);   // lets app.c clear a stale armed indicator
}

static void test_injected_hold_drives_real_gesture_sm(void) {
    reset_world();
    button_inject_hold(2500);                                  // no gpio involved
    set_time_ms(0);    stub_run_last_task_iterations(2);       // debounced press via injection
    set_time_ms(2000); stub_run_last_task_iterations(1);
    TT_ASSERT_EQ(g_last_gesture, BTN_ARMED_PAIRING);           // crosses the pairing threshold live
    set_time_ms(2600); stub_run_last_task_iterations(2);       // injection expired → release
    TT_ASSERT_EQ(g_last_gesture, BTN_PAIRING);
}

TT_MAIN(
    TT_RUN(test_init_fails_when_task_create_fails);
    TT_RUN(test_injected_hold_drives_real_gesture_sm);
    TT_RUN(test_press_emits_press_start_to_disarm);
    TT_RUN(test_quick_tap_emits_short_press);
    TT_RUN(test_medium_hold_arms_then_release_emits_pairing);
    TT_RUN(test_long_hold_arms_factory_then_release_emits_factory);
)
