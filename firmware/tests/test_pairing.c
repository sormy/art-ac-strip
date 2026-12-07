#include "tinytest.h"

#include "esp_timer.h"
#include "led.h"
#include "pairing.h"

extern led_pattern_t g_fake_led_pattern;
void fake_led_reset(void);

#define LOG_MAX 8

static bool   s_log[LOG_MAX];
static int    s_log_len;
static int    s_order[LOG_MAX];
static int    s_order_len;

static void observer_a(bool open) { s_log[s_log_len++] = open; s_order[s_order_len++] = 'a'; }
static void observer_b(bool open) { (void)open; s_order[s_order_len++] = 'b'; }

static void reset(void) {
    fake_led_reset();
    s_log_len = 0;
    s_order_len = 0;
    g_stub_esp_timer_cb = NULL;
    g_stub_esp_timer_start_calls = 0;
    g_stub_esp_timer_stop_calls = 0;
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
}

static void test_one_credential_per_window(void) {
    reset();
    TT_ASSERT(!pairing_claim());    // closed
    pairing_open();
    TT_ASSERT(pairing_claim());
    TT_ASSERT(!pairing_claim());    // one per window
    TT_ASSERT(pairing_is_open());   // claimed, yet still open (a Wi-Fi join finishing)
    pairing_unclaim();              // the enroll failed
    TT_ASSERT(pairing_claim());
    pairing_close("test");
    pairing_open();
    TT_ASSERT(pairing_claim());     // a new window admits again
}

static void test_starts_closed(void) {
    reset();
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT(g_stub_esp_timer_cb != NULL);
}

static void test_open_breathes_and_arms_timeout(void) {
    reset();
    pairing_open();
    TT_ASSERT(pairing_is_open());
    TT_ASSERT_EQ(g_fake_led_pattern, LED_BREATHE);
    TT_ASSERT_EQ(g_stub_esp_timer_start_calls, 1);
}

static void test_timeout_closes(void) {
    reset();
    pairing_add_observer(observer_a);
    pairing_open();
    g_stub_esp_timer_cb(g_stub_esp_timer_arg);
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
    TT_ASSERT_EQ(s_log_len, 2);
    TT_ASSERT(s_log[0] && !s_log[1]);
}

static void test_close_stops_timer_and_notifies(void) {
    reset();
    pairing_add_observer(observer_a);
    pairing_open();
    int stops = g_stub_esp_timer_stop_calls;
    pairing_close("enrolled");
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT_EQ(g_stub_esp_timer_stop_calls, stops + 1);
    TT_ASSERT_EQ(s_log_len, 2);
}

static void test_close_when_closed_is_noop(void) {
    reset();
    pairing_add_observer(observer_a);
    pairing_close("cancelled");
    TT_ASSERT_EQ(s_log_len, 0);
    TT_ASSERT_EQ(g_stub_esp_timer_stop_calls, 0);
}

static void test_reopen_restarts_timeout(void) {
    reset();
    pairing_open();
    pairing_open();
    TT_ASSERT(pairing_is_open());
    TT_ASSERT_EQ(g_stub_esp_timer_start_calls, 2);
}

static void test_observers_run_in_registration_order(void) {
    reset();
    pairing_add_observer(observer_a);
    pairing_add_observer(observer_b);
    pairing_open();
    TT_ASSERT_EQ(s_order_len, 2);
    TT_ASSERT_EQ(s_order[0], 'a');
    TT_ASSERT_EQ(s_order[1], 'b');
}

static void test_observer_list_full(void) {
    reset();
    for (int i = 0; i < PAIRING_MAX_OBSERVERS; i++) TT_ASSERT(pairing_add_observer(observer_b));
    TT_ASSERT(!pairing_add_observer(observer_b));
}

static void test_init_drops_observers(void) {
    reset();
    pairing_add_observer(observer_a);
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    pairing_open();
    TT_ASSERT_EQ(s_log_len, 0);
}

TT_MAIN({
    TT_RUN(test_one_credential_per_window);
    TT_RUN(test_starts_closed);
    TT_RUN(test_open_breathes_and_arms_timeout);
    TT_RUN(test_timeout_closes);
    TT_RUN(test_close_stops_timer_and_notifies);
    TT_RUN(test_close_when_closed_is_noop);
    TT_RUN(test_reopen_restarts_timeout);
    TT_RUN(test_observers_run_in_registration_order);
    TT_RUN(test_observer_list_full);
    TT_RUN(test_init_drops_observers);
})
