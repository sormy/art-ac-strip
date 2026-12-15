#include <string.h>

#include "tinytest.h"
#include "wifi_sm.h"

static wifi_sm_t s;

static bool no_actions(wifi_sm_actions_t a) {
    wifi_sm_actions_t zero = {0};
    return memcmp(&a, &zero, sizeof a) == 0;
}

static void fail_trial(wifi_sm_error_t reason) {
    for (int i = 0; i < WIFI_SM_TRIAL_ATTEMPTS; i++) wifi_sm_disconnected(&s, reason);
}

typedef struct {
    wifi_sm_mode_t  mode;
    wifi_sm_state_t state;
    wifi_sm_creds_t connect;
    bool            set_ap;
    wifi_sm_ap_t    ap;
} boot_case_t;

static void test_boot_follows_saved_mode(void) {
    boot_case_t cases[] = {
        { WIFI_SM_MODE_NONE, WIFI_SM_IDLE, WIFI_SM_CREDS_NONE, false, WIFI_SM_AP_OFF },
        { WIFI_SM_MODE_STATION, WIFI_SM_JOINING, WIFI_SM_CREDS_SAVED, false, WIFI_SM_AP_OFF },
        { WIFI_SM_MODE_AP, WIFI_SM_SERVING, WIFI_SM_CREDS_NONE, true, WIFI_SM_AP_SAVED },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        wifi_sm_actions_t a = wifi_sm_start(&s, cases[i].mode, false);
        TT_ASSERT_EQ(s.state, cases[i].state);
        TT_ASSERT_EQ(a.connect, cases[i].connect);
        TT_ASSERT_EQ(a.set_ap, cases[i].set_ap);
        TT_ASSERT_EQ(a.ap, cases[i].ap);
    }
}

typedef struct {
    wifi_sm_mode_t mode;
    wifi_sm_ap_t   after_close;
} window_case_t;

static void test_window_swaps_in_setup_network(void) {
    window_case_t cases[] = {
        { WIFI_SM_MODE_NONE, WIFI_SM_AP_OFF },
        { WIFI_SM_MODE_STATION, WIFI_SM_AP_OFF },
        { WIFI_SM_MODE_AP, WIFI_SM_AP_SAVED },   // the configured AP comes back
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        wifi_sm_start(&s, cases[i].mode, false);
        wifi_sm_actions_t a = wifi_sm_window(&s, true);
        TT_ASSERT(a.set_ap);
        TT_ASSERT_EQ(a.ap, WIFI_SM_AP_SETUP);
        TT_ASSERT(no_actions(wifi_sm_window(&s, true)));   // already up
        a = wifi_sm_window(&s, false);
        TT_ASSERT(a.set_ap);
        TT_ASSERT_EQ(a.ap, cases[i].after_close);
    }
}

static void test_join_needs_no_window(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_NONE, false);
    wifi_sm_actions_t a = wifi_sm_join(&s);
    TT_ASSERT(a.disconnect);
    TT_ASSERT_EQ(a.connect, WIFI_SM_CREDS_TRIAL);
    TT_ASSERT_EQ(s.state, WIFI_SM_JOINING);
}

static void test_trial_success_saves_and_closes_window(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_NONE, false);
    wifi_sm_window(&s, true);
    wifi_sm_join(&s);
    wifi_sm_actions_t a = wifi_sm_got_ip(&s);
    TT_ASSERT(a.save_trial);
    TT_ASSERT(a.close_window);
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_STATION);
    TT_ASSERT_EQ(s.state, WIFI_SM_CONNECTED);
    TT_ASSERT(wifi_sm_window(&s, false).set_ap);   // the observer closes it: setup goes down
    TT_ASSERT_EQ(s.ap, WIFI_SM_AP_OFF);
}

typedef struct {
    wifi_sm_mode_t  mode;
    wifi_sm_state_t state;
    wifi_sm_creds_t connect;
} fail_case_t;

static void test_failed_trial_keeps_old_mode(void) {
    fail_case_t cases[] = {
        { WIFI_SM_MODE_NONE, WIFI_SM_IDLE, WIFI_SM_CREDS_NONE },
        { WIFI_SM_MODE_STATION, WIFI_SM_JOINING, WIFI_SM_CREDS_SAVED },
        { WIFI_SM_MODE_AP, WIFI_SM_SERVING, WIFI_SM_CREDS_NONE },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        wifi_sm_start(&s, cases[i].mode, false);
        wifi_sm_join(&s);
        for (int n = 1; n < WIFI_SM_TRIAL_ATTEMPTS; n++)
            TT_ASSERT_EQ(wifi_sm_disconnected(&s, WIFI_SM_ERR_AUTH).connect, WIFI_SM_CREDS_TRIAL);
        wifi_sm_actions_t a = wifi_sm_disconnected(&s, WIFI_SM_ERR_AUTH);
        TT_ASSERT_EQ(a.connect, cases[i].connect);
        TT_ASSERT(!a.save_trial);
        TT_ASSERT_EQ(s.mode, cases[i].mode);
        TT_ASSERT_EQ(s.state, cases[i].state);
        TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_AUTH);
        TT_ASSERT(!s.trial);
    }
}

static void test_ap_to_station_keeps_ap_until_lease(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_AP, false);
    wifi_sm_actions_t a = wifi_sm_join(&s);
    TT_ASSERT(!a.set_ap);
    TT_ASSERT_EQ(s.ap, WIFI_SM_AP_SAVED);
    a = wifi_sm_got_ip(&s);
    TT_ASSERT(a.set_ap);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_OFF);
}

static void test_join_clears_last_error(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_NONE, false);
    wifi_sm_join(&s);
    fail_trial(WIFI_SM_ERR_NO_AP);
    wifi_sm_join(&s);
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_NONE);
}

static void test_failed_trial_reports_its_most_telling_reason(void) {
    struct { wifi_sm_error_t attempts[WIFI_SM_TRIAL_ATTEMPTS]; wifi_sm_error_t reported; } cases[] = {
        { { WIFI_SM_ERR_AUTH, WIFI_SM_ERR_AUTH, WIFI_SM_ERR_OTHER }, WIFI_SM_ERR_AUTH },
        { { WIFI_SM_ERR_OTHER, WIFI_SM_ERR_NO_AP, WIFI_SM_ERR_OTHER }, WIFI_SM_ERR_NO_AP },
        { { WIFI_SM_ERR_OTHER, WIFI_SM_ERR_OTHER, WIFI_SM_ERR_OTHER }, WIFI_SM_ERR_OTHER },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
        wifi_sm_join(&s);
        for (int n = 0; n < WIFI_SM_TRIAL_ATTEMPTS; n++) wifi_sm_disconnected(&s, cases[i].attempts[n]);
        TT_ASSERT_EQ(s.last_error, cases[i].reported);
    }
}

static void test_failed_trial_reason_outlives_the_saved_lease(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_got_ip(&s);
    wifi_sm_join(&s);
    fail_trial(WIFI_SM_ERR_NO_AP);
    wifi_sm_got_ip(&s);
    TT_ASSERT_EQ(s.state, WIFI_SM_CONNECTED);
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_NO_AP);
    wifi_sm_join(&s);
    wifi_sm_got_ip(&s);   // a trial that gets its lease clears it
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_NONE);
}

static void test_ap_saved_from_station_switches_now(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_got_ip(&s);
    wifi_sm_actions_t a = wifi_sm_ap_saved(&s);
    TT_ASSERT(a.disconnect);
    TT_ASSERT(a.set_ap);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_SAVED);
    TT_ASSERT_EQ(a.connect, WIFI_SM_CREDS_NONE);
    TT_ASSERT_EQ(s.state, WIFI_SM_SERVING);
}

static void test_ap_saved_in_window_waits_for_close(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_NONE, false);
    wifi_sm_window(&s, true);
    wifi_sm_actions_t a = wifi_sm_ap_saved(&s);
    TT_ASSERT(!a.set_ap);   // the setup network stays until the window closes
    TT_ASSERT(a.close_window);
    a = wifi_sm_window(&s, false);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_SAVED);
}

static void test_ap_saved_while_serving_reapplies(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_AP, false);
    wifi_sm_actions_t a = wifi_sm_ap_saved(&s);
    TT_ASSERT(a.set_ap);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_SAVED);
}

static void test_own_disconnect_ignored(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_join(&s);
    TT_ASSERT(no_actions(wifi_sm_disconnected(&s, WIFI_SM_ERR_NONE)));
    TT_ASSERT_EQ(s.trial_failures, 0);
}

static void test_saved_link_backs_off_to_cap(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_got_ip(&s);
    uint32_t expected = WIFI_SM_BACKOFF_MIN_MS;
    for (int i = 0; i < 10; i++) {
        wifi_sm_actions_t a = wifi_sm_disconnected(&s, WIFI_SM_ERR_NO_AP);
        TT_ASSERT_EQ(a.retry_in_ms, expected);
        TT_ASSERT_EQ(s.state, WIFI_SM_RETRYING);
        TT_ASSERT(!a.set_ap);   // never raises a network on its own
        TT_ASSERT_EQ(wifi_sm_retry_due(&s).connect, WIFI_SM_CREDS_SAVED);
        expected = expected * 2 > WIFI_SM_BACKOFF_MAX_MS ? WIFI_SM_BACKOFF_MAX_MS : expected * 2;
    }
    TT_ASSERT_EQ(expected, WIFI_SM_BACKOFF_MAX_MS);
}

static void test_reconnect_resets_backoff(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_disconnected(&s, WIFI_SM_ERR_OTHER);
    wifi_sm_disconnected(&s, WIFI_SM_ERR_OTHER);
    wifi_sm_got_ip(&s);
    TT_ASSERT_EQ(wifi_sm_disconnected(&s, WIFI_SM_ERR_OTHER).retry_in_ms, WIFI_SM_BACKOFF_MIN_MS);
}

static void test_stale_retry_ignored(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_STATION, false);
    wifi_sm_got_ip(&s);
    TT_ASSERT(no_actions(wifi_sm_retry_due(&s)));
}

static void test_disconnect_outside_station_ignored(void) {
    wifi_sm_mode_t modes[] = { WIFI_SM_MODE_NONE, WIFI_SM_MODE_AP };
    for (size_t i = 0; i < sizeof modes / sizeof modes[0]; i++) {
        wifi_sm_start(&s, modes[i], false);
        TT_ASSERT(no_actions(wifi_sm_disconnected(&s, WIFI_SM_ERR_OTHER)));
    }
}

static void test_forget_erases_and_drops_ap(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_AP, false);
    wifi_sm_actions_t a = wifi_sm_forget(&s);
    TT_ASSERT(a.disconnect);
    TT_ASSERT(a.set_ap);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_OFF);
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_NONE);
    TT_ASSERT_EQ(s.state, WIFI_SM_IDLE);
}

static void test_save_failure_rolls_back(void) {
    wifi_sm_start(&s, WIFI_SM_MODE_NONE, false);
    wifi_sm_join(&s);
    wifi_sm_got_ip(&s);
    wifi_sm_actions_t a = wifi_sm_save_failed(&s);
    TT_ASSERT(a.disconnect);
    TT_ASSERT(a.erase_saved);
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_NONE);
    TT_ASSERT_EQ(s.state, WIFI_SM_IDLE);
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_STORAGE);
}

static void test_auto_setup_pins_setup_network_while_unconfigured(void) {
    wifi_sm_actions_t a = wifi_sm_start(&s, WIFI_SM_MODE_NONE, true);
    TT_ASSERT_EQ(a.ap, WIFI_SM_AP_SETUP);
    wifi_sm_window(&s, true);
    TT_ASSERT(no_actions(wifi_sm_window(&s, false)));   // the window closing doesn't lower it
    wifi_sm_join(&s);
    TT_ASSERT_EQ(wifi_sm_got_ip(&s).ap, WIFI_SM_AP_OFF);   // configured now: the pin lets go
    TT_ASSERT_EQ(wifi_sm_save_failed(&s).ap, WIFI_SM_AP_SETUP);   // unconfigured again
}

static void test_auto_setup_off_when_configured(void) {
    wifi_sm_actions_t a = wifi_sm_start(&s, WIFI_SM_MODE_STATION, true);
    TT_ASSERT(!a.set_ap);
}

static void test_names(void) {
    TT_ASSERT(strcmp(wifi_sm_mode_name(WIFI_SM_MODE_NONE), "none") == 0);
    TT_ASSERT(strcmp(wifi_sm_mode_name(WIFI_SM_MODE_STATION), "station") == 0);
    TT_ASSERT(strcmp(wifi_sm_mode_name(WIFI_SM_MODE_AP), "ap") == 0);
    TT_ASSERT(strcmp(wifi_sm_mode_name((wifi_sm_mode_t)99), "unknown") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name(WIFI_SM_IDLE), "idle") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name(WIFI_SM_JOINING), "joining") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name(WIFI_SM_CONNECTED), "connected") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name(WIFI_SM_RETRYING), "retrying") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name(WIFI_SM_SERVING), "serving") == 0);
    TT_ASSERT(strcmp(wifi_sm_state_name((wifi_sm_state_t)99), "unknown") == 0);
    TT_ASSERT(wifi_sm_error_name(WIFI_SM_ERR_NONE) == NULL);
    TT_ASSERT(strcmp(wifi_sm_error_name(WIFI_SM_ERR_AUTH), "auth_failed") == 0);
    TT_ASSERT(strcmp(wifi_sm_error_name(WIFI_SM_ERR_NO_AP), "ssid_not_found") == 0);
    TT_ASSERT(strcmp(wifi_sm_error_name(WIFI_SM_ERR_OTHER), "join_failed") == 0);
    TT_ASSERT(strcmp(wifi_sm_error_name(WIFI_SM_ERR_STORAGE), "storage_failed") == 0);
}

TT_MAIN({
    TT_RUN(test_boot_follows_saved_mode);
    TT_RUN(test_window_swaps_in_setup_network);
    TT_RUN(test_join_needs_no_window);
    TT_RUN(test_trial_success_saves_and_closes_window);
    TT_RUN(test_failed_trial_keeps_old_mode);
    TT_RUN(test_ap_to_station_keeps_ap_until_lease);
    TT_RUN(test_join_clears_last_error);
    TT_RUN(test_failed_trial_reports_its_most_telling_reason);
    TT_RUN(test_failed_trial_reason_outlives_the_saved_lease);
    TT_RUN(test_ap_saved_from_station_switches_now);
    TT_RUN(test_ap_saved_in_window_waits_for_close);
    TT_RUN(test_ap_saved_while_serving_reapplies);
    TT_RUN(test_own_disconnect_ignored);
    TT_RUN(test_saved_link_backs_off_to_cap);
    TT_RUN(test_reconnect_resets_backoff);
    TT_RUN(test_stale_retry_ignored);
    TT_RUN(test_disconnect_outside_station_ignored);
    TT_RUN(test_forget_erases_and_drops_ap);
    TT_RUN(test_save_failure_rolls_back);
    TT_RUN(test_auto_setup_pins_setup_network_while_unconfigured);
    TT_RUN(test_auto_setup_off_when_configured);
    TT_RUN(test_names);
})
