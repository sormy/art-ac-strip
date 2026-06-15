#include "tinytest.h"
#include "led.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern uint32_t  g_stub_ledc_duty[8];
extern esp_err_t g_stub_ledc_timer_config_err;
extern esp_err_t g_stub_ledc_channel_config_err;
extern esp_err_t g_stub_ledc_set_duty_err;
extern int       g_stub_xtaskcreate_fail;
extern void      stub_run_last_task_iterations(int n);

#define DUTY      g_stub_ledc_duty[0]
#define DUTY_FULL 256u

static void reset_world(void) {
    g_stub_ledc_timer_config_err   = ESP_OK;
    g_stub_ledc_channel_config_err = ESP_OK;
    g_stub_ledc_set_duty_err       = ESP_OK;
    g_stub_xtaskcreate_fail        = 0;
    for (int i = 0; i < 8; i++) g_stub_ledc_duty[i] = 0;
    (void)led_init();
}

static void test_init_fails_when_task_create_fails(void) {
    reset_world();
    g_stub_xtaskcreate_fail = 1;
    TT_ASSERT_EQ(led_init(), ESP_ERR_NO_MEM);
}

static void test_task_drives_active_pattern(void) {
    reset_world();                       // led_init captured led_task
    led_set_pattern(LED_SOLID);
    stub_run_last_task_iterations(1);    // runs led_task → led_pattern_tick
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
}

static void tick_n(int n) { for (int i = 0; i < n; i++) led_pattern_tick(); }

static void test_init_succeeds(void) {
    reset_world();
    TT_ASSERT_EQ(led_init(), ESP_OK);
}

static void test_init_propagates_timer_error(void) {
    reset_world();
    g_stub_ledc_timer_config_err = ESP_FAIL;
    TT_ASSERT_EQ(led_init(), ESP_FAIL);
}

static void test_init_propagates_channel_error(void) {
    reset_world();
    g_stub_ledc_channel_config_err = ESP_FAIL;
    TT_ASSERT_EQ(led_init(), ESP_FAIL);
}

static void test_off_is_dark(void) {
    reset_world();
    led_set_pattern(LED_OFF);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, 0);
}

static void test_solid_is_full(void) {
    reset_world();
    led_set_pattern(LED_SOLID);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
}

static void test_slow_blink_on_then_off(void) {
    reset_world();
    led_set_pattern(LED_SLOW_BLINK);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);   // first half = on
    tick_n(50);
    TT_ASSERT_EQ(DUTY, 0);           // crossed into the off half
}

static void test_fast_blink_on_then_off(void) {
    reset_world();
    led_set_pattern(LED_FAST_BLINK);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);
}

static void test_breathe_ramps_up_from_zero(void) {
    reset_world();
    led_set_pattern(LED_BREATHE);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, 0);
    tick_n(50);
    TT_ASSERT(DUTY > 0);
}

static void test_double_blink_on_gap_on_rest(void) {
    reset_world();
    led_set_pattern(LED_DOUBLE_BLINK);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);   // first blip
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);           // gap between the pair
    tick_n(11);
    TT_ASSERT_EQ(DUTY, DUTY_FULL);   // second blip
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);           // rest before repeating
}

static void test_set_pattern_restarts_phase(void) {
    reset_world();
    led_set_pattern(LED_SLOW_BLINK);
    tick_n(60);                      // somewhere in the off half
    led_set_pattern(LED_FAST_BLINK);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);   // fresh pattern starts lit
}

static void test_tick_survives_ledc_error(void) {
    reset_world();
    led_set_pattern(LED_SOLID);
    g_stub_ledc_set_duty_err = ESP_FAIL;
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, 0);           // write rejected, no crash
}

TT_MAIN(
    TT_RUN(test_init_succeeds);
    TT_RUN(test_init_fails_when_task_create_fails);
    TT_RUN(test_task_drives_active_pattern);
    TT_RUN(test_init_propagates_timer_error);
    TT_RUN(test_init_propagates_channel_error);
    TT_RUN(test_off_is_dark);
    TT_RUN(test_solid_is_full);
    TT_RUN(test_slow_blink_on_then_off);
    TT_RUN(test_fast_blink_on_then_off);
    TT_RUN(test_breathe_ramps_up_from_zero);
    TT_RUN(test_double_blink_on_gap_on_rest);
    TT_RUN(test_set_pattern_restarts_phase);
    TT_RUN(test_tick_survives_ledc_error);
)
