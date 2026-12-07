#include "tinytest.h"
#include "led.h"

#include <string.h>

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
    (void)led_init();   // resets the indicator state to all-off
}

static void tick_n(int n) { for (int i = 0; i < n; i++) led_pattern_tick(); }

// ---- init -----------------------------------------------------------------

static void test_init_succeeds(void) {
    reset_world();
    TT_ASSERT_EQ(led_init(), ESP_OK);
}

static void test_init_fails_when_task_create_fails(void) {
    reset_world();
    g_stub_xtaskcreate_fail = 1;
    TT_ASSERT_EQ(led_init(), ESP_ERR_NO_MEM);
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

static void test_task_drives_active_pattern(void) {
    reset_world();                       // led_init captured led_task
    led_set_connected(LED_LINK_BLE, true);
    stub_run_last_task_iterations(1);    // runs led_task → led_pattern_tick
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
}

// ---- indicator resolution (the priority that was missing) -----------------

static void test_resolve_priority_order(void) {
    reset_world();
    TT_ASSERT_EQ(led_current(), LED_OFF);            // nothing set → idle
    led_set_connected(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_SOLID);
    led_set_pairing(true);
    TT_ASSERT_EQ(led_current(), LED_BREATHE);        // pairing window outranks a connection
    led_set_ota(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_DOUBLE_BLINK);   // OTA outranks the pairing window
    led_set_armed(LED_ARM_FACTORY);
    TT_ASSERT_EQ(led_current(), LED_SLOW_BLINK);     // a live button-hold outranks OTA
    led_set_fault(true);
    TT_ASSERT_EQ(led_current(), LED_FAST_BLINK);     // a fault outranks everything
}

static void test_armed_survives_a_connect(void) {    // the old bug: a connect cancelled the breathing
    reset_world();
    led_set_armed(LED_ARM_PAIRING);
    TT_ASSERT_EQ(led_current(), LED_BREATHE);
    led_set_connected(LED_LINK_BLE, true);                         // a client connects mid-hold
    TT_ASSERT_EQ(led_current(), LED_BREATHE);        // breathing holds — the connect can't clobber it
}

static void test_clearing_inputs_falls_back(void) {
    reset_world();
    led_set_pairing(true);
    led_set_connected(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_BREATHE);
    led_set_pairing(false);                          // window closes, still connected
    TT_ASSERT_EQ(led_current(), LED_SOLID);
    led_set_connected(LED_LINK_BLE, false);
    TT_ASSERT_EQ(led_current(), LED_OFF);
}

// ---- typical scenarios (end-to-end flows through the resolver) -------------

static void test_scenario_pairing_flow(void) {
    reset_world();
    TT_ASSERT_EQ(led_current(), LED_OFF);            // idle
    led_set_armed(LED_ARM_PAIRING);                  // hold past the pairing threshold
    TT_ASSERT_EQ(led_current(), LED_BREATHE);
    led_set_armed(LED_ARM_NONE);                     // released → window opens
    led_set_pairing(true);
    TT_ASSERT_EQ(led_current(), LED_BREATHE);        // breathing continues seamlessly
    led_set_connected(LED_LINK_BLE, true);                         // the new client connects, window still open
    TT_ASSERT_EQ(led_current(), LED_BREATHE);
    led_set_pairing(false);                          // bond completes → window closes
    TT_ASSERT_EQ(led_current(), LED_SOLID);          // now just "connected"
    led_set_connected(LED_LINK_BLE, false);                        // client leaves
    TT_ASSERT_EQ(led_current(), LED_OFF);
}

static void test_scenario_factory_hold_while_connected(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_SOLID);
    led_set_armed(LED_ARM_PAIRING);                  // start holding — feedback must win over SOLID
    TT_ASSERT_EQ(led_current(), LED_BREATHE);
    led_set_armed(LED_ARM_FACTORY);                  // keep holding past the factory threshold
    TT_ASSERT_EQ(led_current(), LED_SLOW_BLINK);
}

static void test_scenario_fault_latches_through_ota(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    led_set_ota(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_DOUBLE_BLINK);
    led_set_fault(true);                             // relay fault mid-flash
    TT_ASSERT_EQ(led_current(), LED_FAST_BLINK);
    led_set_ota(LED_LINK_BLE, false);                              // OTA ends, fault still latched
    TT_ASSERT_EQ(led_current(), LED_FAST_BLINK);
    led_set_fault(false);                            // a clean reconnect clears it
    TT_ASSERT_EQ(led_current(), LED_SOLID);
}

static void test_scenario_ota_over_connection(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    led_set_ota(LED_LINK_BLE, true);
    TT_ASSERT_EQ(led_current(), LED_DOUBLE_BLINK);
    led_set_ota(LED_LINK_BLE, false);                              // flash done, link still up
    TT_ASSERT_EQ(led_current(), LED_SOLID);
}

// ---- pattern rendering ----------------------------------------------------

static led_pattern_t g_obs_last;
static int           g_obs_calls;
static void obs(led_pattern_t p) { g_obs_last = p; g_obs_calls++; }

static void test_observer_fires_on_pattern_change_only(void) {
    reset_world();
    g_obs_calls = 0;
    led_set_observer(obs);
    led_set_connected(LED_LINK_BLE, true);
    TT_ASSERT_EQ(g_obs_calls, 1);
    TT_ASSERT_EQ(g_obs_last, LED_SOLID);
    led_set_connected(LED_LINK_BLE, true);          // same resolved pattern → silent
    TT_ASSERT_EQ(g_obs_calls, 1);
    led_set_pairing(true);            // pairing outranks connected → BREATHE
    TT_ASSERT_EQ(g_obs_calls, 2);
    TT_ASSERT_EQ(g_obs_last, LED_BREATHE);
    led_set_observer(NULL);
}

static void test_pattern_names_are_stable_tokens(void) {
    TT_ASSERT(strcmp(led_pattern_name(LED_OFF), "OFF") == 0);
    TT_ASSERT(strcmp(led_pattern_name(LED_SOLID), "SOLID") == 0);
    TT_ASSERT(strcmp(led_pattern_name(LED_SLOW_BLINK), "BLINK_SLOW") == 0);
    TT_ASSERT(strcmp(led_pattern_name(LED_FAST_BLINK), "BLINK_FAST") == 0);
    TT_ASSERT(strcmp(led_pattern_name(LED_BREATHE), "BREATHE") == 0);
    TT_ASSERT(strcmp(led_pattern_name(LED_DOUBLE_BLINK), "DOUBLE_BLINK") == 0);
}

static void test_off_is_dark(void) {
    reset_world();                       // reset leaves the indicator OFF
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, 0);
}

static void test_solid_is_full(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
}

static void test_slow_blink_on_then_off(void) {
    reset_world();
    led_set_armed(LED_ARM_FACTORY);      // factory-armed → slow blink
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);       // first half = on
    tick_n(50);
    TT_ASSERT_EQ(DUTY, 0);               // crossed into the off half
}

static void test_fast_blink_on_then_off(void) {
    reset_world();
    led_set_fault(true);                 // fault → fast blink
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);
}

static void test_breathe_starts_full_and_eases_down(void) {
    reset_world();
    led_set_pairing(true);               // window open → breathe
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);       // enters at peak — no flash-to-black on the switch from SOLID
    tick_n(50);
    TT_ASSERT(DUTY < DUTY_FULL);         // easing down from full, not ramping up from zero
}

static void test_double_blink_on_gap_on_rest(void) {
    reset_world();
    led_set_ota(LED_LINK_BLE, true);                   // OTA → double blink
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);       // first blip
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);               // gap between the pair
    tick_n(11);
    TT_ASSERT_EQ(DUTY, DUTY_FULL);       // second blip
    tick_n(10);
    TT_ASSERT_EQ(DUTY, 0);               // rest before repeating
}

static void test_pattern_switch_restarts_phase(void) {
    reset_world();
    led_set_armed(LED_ARM_FACTORY);      // slow blink
    tick_n(60);                          // somewhere in the off half
    led_set_fault(true);                 // fault preempts → fast blink
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, DUTY_FULL);       // fresh pattern starts lit
}

static void test_tick_survives_ledc_error(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    g_stub_ledc_set_duty_err = ESP_FAIL;
    led_pattern_tick();
    TT_ASSERT_EQ(DUTY, 0);               // write rejected, no crash
}

static void test_ota_per_link(void) {
    reset_world();
    led_set_ota(LED_LINK_WIFI, true);
    led_set_ota(LED_LINK_BLE, false);   // BLE's refresh mustn't end the LAN update's blink
    TT_ASSERT_EQ(led_current(), LED_DOUBLE_BLINK);
    led_set_ota(LED_LINK_WIFI, false);
    TT_ASSERT_EQ(led_current(), LED_OFF);
}

static void test_links_are_independent(void) {
    reset_world();
    led_set_connected(LED_LINK_BLE, true);
    led_set_connected(LED_LINK_WIFI, true);
    led_set_connected(LED_LINK_BLE, false);
    TT_ASSERT_EQ(led_current(), LED_SOLID);   // Wi-Fi still up
    led_set_connected(LED_LINK_WIFI, false);
    TT_ASSERT_EQ(led_current(), LED_OFF);
}

TT_MAIN(
    TT_RUN(test_init_succeeds);
    TT_RUN(test_init_fails_when_task_create_fails);
    TT_RUN(test_init_propagates_timer_error);
    TT_RUN(test_init_propagates_channel_error);
    TT_RUN(test_task_drives_active_pattern);
    TT_RUN(test_resolve_priority_order);
    TT_RUN(test_armed_survives_a_connect);
    TT_RUN(test_clearing_inputs_falls_back);
    TT_RUN(test_scenario_pairing_flow);
    TT_RUN(test_scenario_factory_hold_while_connected);
    TT_RUN(test_scenario_fault_latches_through_ota);
    TT_RUN(test_scenario_ota_over_connection);
    TT_RUN(test_observer_fires_on_pattern_change_only);
    TT_RUN(test_pattern_names_are_stable_tokens);
    TT_RUN(test_off_is_dark);
    TT_RUN(test_solid_is_full);
    TT_RUN(test_slow_blink_on_then_off);
    TT_RUN(test_fast_blink_on_then_off);
    TT_RUN(test_breathe_starts_full_and_eases_down);
    TT_RUN(test_double_blink_on_gap_on_rest);
    TT_RUN(test_pattern_switch_restarts_phase);
    TT_RUN(test_tick_survives_ledc_error);
    TT_RUN(test_links_are_independent);
    TT_RUN(test_ota_per_link);
)
