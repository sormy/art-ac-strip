#include "tinytest.h"
#include "button_sm.h"

// Matches the Kconfig defaults in tests/stubs/sdkconfig.h.
#define PAIRING_MS 2000u
#define FACTORY_MS 10000u

static button_gesture_t feed_stable(button_sm_t *b, bool raw, uint32_t t) {
    button_sm_feed(b, raw, t);          // first sample
    return button_sm_feed(b, raw, t);   // second confirms the debounce
}

static void test_quick_tap_is_short_press(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 100);
    TT_ASSERT_EQ(feed_stable(&b, false, 100 + 400), BTN_SHORT);
}

static void test_single_bounce_does_not_register_press(void) {
    button_sm_t b; button_sm_reset(&b);
    TT_ASSERT_EQ(button_sm_feed(&b, true, 0), BTN_NONE);   // one noisy sample
    feed_stable(&b, false, 10);
    TT_ASSERT(!b.pressed);
}

static void test_crossing_pairing_threshold_arms_while_held(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 0);
    TT_ASSERT_EQ(button_sm_feed(&b, true, PAIRING_MS), BTN_ARMED_PAIRING);   // fires before release
    TT_ASSERT_EQ(button_sm_feed(&b, true, PAIRING_MS + 500), BTN_NONE);      // only once
}

static void test_medium_hold_release_is_pairing(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 0);
    (void)button_sm_feed(&b, true, PAIRING_MS);           // armed while held
    TT_ASSERT_EQ(feed_stable(&b, false, 3000), BTN_PAIRING);
}

static void test_just_under_pairing_is_short_press(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 0);
    TT_ASSERT_EQ(feed_stable(&b, false, PAIRING_MS - 1), BTN_SHORT);
}

static void test_crossing_factory_threshold_arms_while_held(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 0);
    TT_ASSERT_EQ(button_sm_feed(&b, true, PAIRING_MS), BTN_ARMED_PAIRING);
    TT_ASSERT_EQ(button_sm_feed(&b, true, FACTORY_MS), BTN_ARMED_FACTORY);   // fires before release
    TT_ASSERT_EQ(button_sm_feed(&b, true, FACTORY_MS + 500), BTN_NONE);      // only once
}

static void test_release_in_factory_zone_is_factory(void) {
    button_sm_t b; button_sm_reset(&b);
    feed_stable(&b, true, 0);
    (void)button_sm_feed(&b, true, FACTORY_MS);           // armed factory while held
    TT_ASSERT_EQ(feed_stable(&b, false, FACTORY_MS + 50), BTN_FACTORY);   // executes on release
}

static void test_press_edge_emits_press_start(void) {
    button_sm_t b; button_sm_reset(&b);
    TT_ASSERT_EQ(feed_stable(&b, true, 0), BTN_PRESS_START);
}

TT_MAIN(
    TT_RUN(test_press_edge_emits_press_start);
    TT_RUN(test_quick_tap_is_short_press);
    TT_RUN(test_single_bounce_does_not_register_press);
    TT_RUN(test_crossing_pairing_threshold_arms_while_held);
    TT_RUN(test_medium_hold_release_is_pairing);
    TT_RUN(test_just_under_pairing_is_short_press);
    TT_RUN(test_crossing_factory_threshold_arms_while_held);
    TT_RUN(test_release_in_factory_zone_is_factory);
)
