#include <string.h>

#include "tinytest.h"

#include "esp_netif.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "led.h"
#include "mdns.h"
#include "nvs.h"
#include "pairing.h"
#include "wifi.h"

extern led_pattern_t g_fake_led_pattern;
void fake_led_reset(void);

#define DEVICE   "art-ac-strip-a1b2c3"
#define HOME     "home"
#define PSK      "hunter22"
#define LEASE    0x0a01a8c0u   // 192.168.1.10
#define AP_IP    0x0104a8c0u   // 192.168.4.1
#define RETRY    "wifi_retry"
#define APPLY    "wifi_apply"

static void ignore_window(bool open) { (void)open; }

static void boot(void) {   // re-init over whatever NVS holds, like a reboot
    stub_wifi_reset();
    fake_led_reset();
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(wifi_init(DEVICE), ESP_OK);
}

static void fresh(void) {
    nvs_stub_reset();
    boot();
}

static void got_ip(void) {
    ip_event_got_ip_t e = { .ip_info.ip.addr = LEASE };
    stub_event_post(IP_EVENT, IP_EVENT_STA_GOT_IP, &e);
}

static void dropped(uint8_t reason) {
    wifi_event_sta_disconnected_t e = { .reason = reason };
    stub_event_post(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, &e);
}

static void join(const char *ssid, const char *psk) {
    TT_ASSERT_EQ(wifi_join(ssid, psk), WIFI_OK);
    TT_ASSERT(stub_esp_timer_fire(APPLY));
}

static void join_station(void) {
    join(HOME, PSK);
    got_ip();
}

static void switch_to_ap(const char *ssid, const char *psk) {
    TT_ASSERT_EQ(wifi_set_ap(ssid, psk), WIFI_OK);
    TT_ASSERT(stub_esp_timer_fire(APPLY));
}

static wifi_status_t status(void) {
    wifi_status_t s;
    wifi_get_status(&s);
    return s;
}

static bool ap_ssid_is(const char *ssid) { return strcmp((char *)g_stub_wifi_ap_cfg.ap.ssid, ssid) == 0; }

static void test_init_unconfigured(void) {
    fresh();
    TT_ASSERT(g_stub_wifi_storage_ram);   // the stack must never persist trial credentials itself
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 0);
    TT_ASSERT(strcmp(g_stub_netif_hostname, DEVICE) == 0);
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_NONE);
    TT_ASSERT_EQ(s.state, WIFI_SM_IDLE);
    TT_ASSERT_EQ(s.ssid[0], '\0');
    TT_ASSERT(!s.setup);
}

static void test_mdns_advertises_service(void) {
    fresh();
    TT_ASSERT(strcmp(g_stub_mdns_hostname, DEVICE) == 0);
    TT_ASSERT_EQ(g_stub_mdns_port, WIFI_HTTP_PORT);
    TT_ASSERT_EQ(g_stub_mdns_txt_count, 4);
    TT_ASSERT(strcmp(g_stub_mdns_txt[0][0], "v") == 0);
    TT_ASSERT(strcmp(g_stub_mdns_txt[1][1], "6") == 0);
    TT_ASSERT(strcmp(g_stub_mdns_txt[2][1], "open") == 0);
    TT_ASSERT(strcmp(g_stub_mdns_txt[3][1], "1.2.3") == 0);
}

static void test_name_rides_in_txt(void) {
    fresh();
    TT_ASSERT_EQ(wifi_set_name("Grow lights"), ESP_OK);
    TT_ASSERT(strcmp(g_stub_mdns_name, "Grow lights") == 0);
    TT_ASSERT_EQ(wifi_set_name(""), ESP_OK);
    TT_ASSERT_EQ(g_stub_mdns_name[0], '\0');
    g_stub_mdns_txt_remove_err = ESP_ERR_NOT_FOUND;            // the service itself is gone
    TT_ASSERT_EQ(wifi_set_name(""), ESP_ERR_NOT_FOUND);
    g_stub_mdns_txt_remove_err = ESP_OK;
}

static void test_init_propagates_errors(void) {
    esp_err_t *knobs[] = {
        &g_stub_netif_init_err, &g_stub_event_loop_err, &g_stub_wifi_init_err,
        &g_stub_event_register_err, &g_stub_wifi_set_mode_err, &g_stub_mdns_err,
    };
    for (size_t i = 0; i < sizeof knobs / sizeof knobs[0]; i++) {
        nvs_stub_reset();
        stub_wifi_reset();
        TT_ASSERT_EQ(pairing_init(), ESP_OK);
        *knobs[i] = ESP_FAIL;
        TT_ASSERT_EQ(wifi_init(DEVICE), ESP_FAIL);
    }
}

static void test_init_tolerates_running_event_loop(void) {
    nvs_stub_reset();
    stub_wifi_reset();
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    g_stub_event_loop_err = ESP_ERR_INVALID_STATE;
    TT_ASSERT_EQ(wifi_init(DEVICE), ESP_OK);
}

static void test_init_fails_when_observers_full(void) {
    nvs_stub_reset();
    stub_wifi_reset();
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    for (int i = 0; i < PAIRING_MAX_OBSERVERS; i++) TT_ASSERT(pairing_add_observer(ignore_window));
    TT_ASSERT_EQ(wifi_init(DEVICE), ESP_ERR_NO_MEM);
}

static void test_window_raises_setup_network(void) {
    fresh();
    pairing_open();
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_APSTA);
    TT_ASSERT(ap_ssid_is(DEVICE));
    TT_ASSERT(strcmp((char *)g_stub_wifi_ap_cfg.ap.password, DEVICE) == 0);
    TT_ASSERT_EQ(g_stub_wifi_ap_cfg.ap.authmode, WIFI_AUTH_WPA2_WPA3_PSK);
    TT_ASSERT(status().setup);
    pairing_close("test");
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    TT_ASSERT(!status().setup);
}

static void test_ap_errors_are_survived(void) {
    fresh();
    g_stub_wifi_set_mode_err = ESP_FAIL;
    pairing_open();
    pairing_close("test");
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);   // unchanged; logged, nothing to roll back
}

typedef struct {
    const char   *ssid;
    const char   *psk;
    wifi_result_t join;
    wifi_result_t ap;
} input_case_t;

static void test_inputs_validated(void) {
    input_case_t cases[] = {
        { "", PSK, WIFI_ERR_BAD_ARG, WIFI_OK },   // an AP may default its name
        { "123456789012345678901234567890123", PSK, WIFI_ERR_BAD_ARG, WIFI_ERR_BAD_ARG },   // 33 chars
        { HOME, "short", WIFI_ERR_BAD_ARG, WIFI_ERR_BAD_ARG },
        { HOME, "1234567890123456789012345678901234567890123456789012345678901234", WIFI_ERR_BAD_ARG,
          WIFI_ERR_BAD_ARG },   // 64
        { HOME, "", WIFI_OK, WIFI_OK },   // open network
        { "12345678901234567890123456789012", "12345678", WIFI_OK, WIFI_OK },   // both at their bounds
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        fresh();
        TT_ASSERT_EQ(wifi_join(cases[i].ssid, cases[i].psk), cases[i].join);
        TT_ASSERT_EQ(wifi_set_ap(cases[i].ssid, cases[i].psk), cases[i].ap);
    }
}

static void test_range_check_scans_for_the_network(void) {
    fresh();
    TT_ASSERT(wifi_in_range(HOME));
    g_stub_wifi_scan_found = 0;
    TT_ASSERT(!wifi_in_range(HOME));
    g_stub_wifi_scan_err = ESP_FAIL;   // mid-connect: unchecked, the join reports it
    TT_ASSERT(wifi_in_range(HOME));
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 0);
}

static void test_join_needs_no_scan(void) {
    fresh();
    g_stub_wifi_scan_found = 0;
    join(HOME, PSK);
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 1);
}

static void test_join_starts_after_the_reply(void) {
    fresh();
    TT_ASSERT_EQ(wifi_join(HOME, PSK), WIFI_OK);
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 0);   // the network under the caller's reply stays up
    TT_ASSERT(stub_esp_timer_fire(APPLY));
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 1);
}

static void test_join_configures_station(void) {
    fresh();
    join(HOME, PSK);   // no window needed: the caller authorizes
    TT_ASSERT(strcmp((char *)g_stub_wifi_sta_cfg.sta.ssid, HOME) == 0);
    TT_ASSERT(strcmp((char *)g_stub_wifi_sta_cfg.sta.password, PSK) == 0);
    TT_ASSERT_EQ(g_stub_wifi_sta_cfg.sta.threshold.authmode, WIFI_AUTH_WPA2_PSK);
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.state, WIFI_SM_JOINING);
    TT_ASSERT(strcmp(s.ssid, HOME) == 0);
}

static void test_open_network_accepts_any_auth(void) {
    fresh();
    wifi_join(HOME, "");
    TT_ASSERT_EQ(g_stub_wifi_sta_cfg.sta.threshold.authmode, WIFI_AUTH_OPEN);
}

static void test_station_join_saves_closes_window_and_lights(void) {
    fresh();
    pairing_open();
    join_station();
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_STATION);
    TT_ASSERT_EQ(s.state, WIFI_SM_CONNECTED);
    TT_ASSERT_EQ(s.ip, LEASE);
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT(!s.setup);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);
}

static void test_station_rejoined_after_reboot(void) {
    fresh();
    join_station();
    boot();
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 1);
    TT_ASSERT(strcmp((char *)g_stub_wifi_sta_cfg.sta.ssid, HOME) == 0);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_STATION);
}

static void test_unconfirmed_join_not_saved(void) {
    fresh();
    wifi_join(HOME, PSK);
    boot();   // power cut before the lease
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 0);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_NONE);
}

static void test_wrong_password_reported(void) {
    fresh();
    pairing_open();
    wifi_join(HOME, PSK);
    for (int i = 0; i < WIFI_SM_TRIAL_ATTEMPTS; i++) dropped(WIFI_REASON_AUTH_FAIL);
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.state, WIFI_SM_IDLE);
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_AUTH);
    TT_ASSERT(pairing_is_open());   // free to try again
}

typedef struct {
    uint8_t         reason;
    wifi_sm_error_t want;
} reason_case_t;

static void test_disconnect_reasons_classified(void) {
    reason_case_t cases[] = {
        { WIFI_REASON_AUTH_FAIL, WIFI_SM_ERR_AUTH },
        { WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT, WIFI_SM_ERR_AUTH },
        { WIFI_REASON_HANDSHAKE_TIMEOUT, WIFI_SM_ERR_AUTH },
        { WIFI_REASON_NO_AP_FOUND, WIFI_SM_ERR_NO_AP },
        { WIFI_REASON_BEACON_TIMEOUT, WIFI_SM_ERR_OTHER },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        fresh();
        wifi_join(HOME, PSK);
        for (int n = 0; n < WIFI_SM_TRIAL_ATTEMPTS; n++) dropped(cases[i].reason);
        TT_ASSERT_EQ(status().last_error, cases[i].want);
    }
}

static void test_own_leave_ignored(void) {
    fresh();
    join_station();
    g_stub_esp_timer_start_calls = 0;
    dropped(WIFI_REASON_ASSOC_LEAVE);
    TT_ASSERT_EQ(g_stub_esp_timer_start_calls, 0);
}

static void test_lost_link_retries_with_backoff(void) {
    fresh();
    join_station();
    g_stub_wifi_connect_calls = 0;
    g_stub_esp_timer_start_calls = 0;
    dropped(WIFI_REASON_BEACON_TIMEOUT);
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.state, WIFI_SM_RETRYING);
    TT_ASSERT_EQ(s.ip, 0);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
    TT_ASSERT_EQ(g_stub_esp_timer_start_calls, 1);
    TT_ASSERT(stub_esp_timer_fire(RETRY));   // backoff elapsed
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 1);
    TT_ASSERT_EQ(status().state, WIFI_SM_JOINING);
}

static void test_station_save_failure_rolls_back(void) {
    fresh();
    wifi_join(HOME, PSK);
    g_stub_nvs_open_err = ESP_FAIL;
    got_ip();
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_NONE);
    TT_ASSERT_EQ(s.last_error, WIFI_SM_ERR_STORAGE);
    TT_ASSERT_EQ(s.ssid[0], '\0');
    g_stub_nvs_open_err = ESP_OK;
    boot();
    TT_ASSERT_EQ(g_stub_wifi_connect_calls, 0);
}

static void test_ap_defaults_to_open_device_network(void) {
    fresh();
    TT_ASSERT_EQ(wifi_set_ap("", ""), WIFI_OK);
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);   // not yet: the reply goes out first
    wifi_status_t s = status();
    TT_ASSERT_EQ(s.mode, WIFI_SM_MODE_AP);   // but the reply already says so
    TT_ASSERT(strcmp(s.ssid, DEVICE) == 0);
    TT_ASSERT(stub_esp_timer_fire(APPLY));
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_APSTA);
    TT_ASSERT(ap_ssid_is(DEVICE));
    TT_ASSERT_EQ(g_stub_wifi_ap_cfg.ap.authmode, WIFI_AUTH_OPEN);
    s = status();
    TT_ASSERT_EQ(s.state, WIFI_SM_SERVING);
    TT_ASSERT_EQ(s.ip, AP_IP);
}

static void test_ap_with_password_survives_reboot(void) {
    fresh();
    switch_to_ap("barn", PSK);
    TT_ASSERT_EQ(g_stub_wifi_ap_cfg.ap.authmode, WIFI_AUTH_WPA2_WPA3_PSK);
    boot();
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_APSTA);
    TT_ASSERT(ap_ssid_is("barn"));
    TT_ASSERT(strcmp((char *)g_stub_wifi_ap_cfg.ap.password, PSK) == 0);
    TT_ASSERT(strcmp(status().ssid, "barn") == 0);
}

static void test_ap_storage_failure_changes_nothing(void) {
    fresh();
    g_stub_nvs_open_err = ESP_FAIL;
    TT_ASSERT_EQ(wifi_set_ap("barn", PSK), WIFI_ERR_STORAGE);
    stub_esp_timer_fire(APPLY);
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_NONE);
}

static void test_ap_set_in_window_waits_for_close(void) {
    fresh();
    pairing_open();
    switch_to_ap("barn", "");
    TT_ASSERT(!pairing_is_open());   // a Wi-Fi change spends the window...
    TT_ASSERT(ap_ssid_is("barn"));   // ...and the configured AP replaces the setup network
}

static void test_window_swaps_out_a_running_ap(void) {
    fresh();
    switch_to_ap("barn", PSK);
    pairing_open();
    TT_ASSERT(ap_ssid_is(DEVICE));
    pairing_close("test");
    TT_ASSERT(ap_ssid_is("barn"));
}

static void test_ap_clients_light_the_led(void) {
    fresh();
    switch_to_ap("barn", "");
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
    stub_event_post(WIFI_EVENT, WIFI_EVENT_AP_STACONNECTED, NULL);
    stub_event_post(WIFI_EVENT, WIFI_EVENT_AP_STACONNECTED, NULL);
    TT_ASSERT_EQ(status().clients, 2);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);
    stub_event_post(WIFI_EVENT, WIFI_EVENT_AP_STADISCONNECTED, NULL);
    stub_event_post(WIFI_EVENT, WIFI_EVENT_AP_STADISCONNECTED, NULL);
    stub_event_post(WIFI_EVENT, WIFI_EVENT_AP_STADISCONNECTED, NULL);   // late event after a reset
    TT_ASSERT_EQ(status().clients, 0);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_ap_to_station_keeps_ap_until_lease(void) {
    fresh();
    switch_to_ap("barn", "");
    TT_ASSERT_EQ(wifi_join(HOME, PSK), WIFI_OK);
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_APSTA);
    got_ip();
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_STATION);
}

static void test_forget_returns_to_none(void) {
    fresh();
    switch_to_ap("barn", "");
    TT_ASSERT_EQ(wifi_forget(), WIFI_OK);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_NONE);
    TT_ASSERT(stub_esp_timer_fire(APPLY));
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    boot();
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_NONE);
}

static void test_forget_storage_failure_reported(void) {
    fresh();
    join_station();
    g_stub_nvs_open_err = ESP_FAIL;
    TT_ASSERT_EQ(wifi_forget(), WIFI_ERR_STORAGE);
    TT_ASSERT_EQ(status().mode, WIFI_SM_MODE_STATION);   // nothing changed
}

static void test_back_to_back_changes_apply_in_order(void) {
    fresh();
    TT_ASSERT_EQ(wifi_set_ap("barn", ""), WIFI_OK);
    TT_ASSERT_EQ(wifi_forget(), WIFI_OK);   // the queued AP switch runs now, before forget queues
    TT_ASSERT(ap_ssid_is("barn"));
    TT_ASSERT(stub_esp_timer_fire(APPLY));
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
    TT_ASSERT(stub_esp_timer_fire(APPLY));   // a stale fire is harmless
    TT_ASSERT_EQ(g_stub_wifi_mode, WIFI_MODE_STA);
}

static void test_connect_error_survived(void) {
    fresh();
    g_stub_wifi_connect_err = ESP_FAIL;
    TT_ASSERT_EQ(wifi_join(HOME, PSK), WIFI_OK);   // the stack's disconnect event drives the retry
    TT_ASSERT_EQ(status().state, WIFI_SM_JOINING);
}

static void test_setup_address_only_while_window_open(void) {
    fresh();
    TT_ASSERT(!wifi_is_setup_address(AP_IP));
    TT_ASSERT(!wifi_is_setup_address(WIFI_ADDR_UNKNOWN));
    pairing_open();
    TT_ASSERT(wifi_is_setup_address(AP_IP));
    TT_ASSERT(wifi_is_setup_address(WIFI_ADDR_UNKNOWN));   // fail closed
    TT_ASSERT(!wifi_is_setup_address(LEASE));              // the station side stays in control
    pairing_close("test");
    switch_to_ap("barn", "");
    TT_ASSERT(!wifi_is_setup_address(AP_IP));              // the configured AP is a control network
}

static void test_rssi_only_when_connected(void) {
    fresh();
    g_stub_wifi_rssi = -55;
    TT_ASSERT_EQ(status().rssi, 0);
    join_station();
    TT_ASSERT_EQ(status().rssi, -55);
    g_stub_wifi_ap_info_err = ESP_FAIL;
    TT_ASSERT_EQ(status().rssi, 0);
}

TT_MAIN({
    TT_RUN(test_init_unconfigured);
    TT_RUN(test_mdns_advertises_service);
    TT_RUN(test_name_rides_in_txt);
    TT_RUN(test_init_propagates_errors);
    TT_RUN(test_init_tolerates_running_event_loop);
    TT_RUN(test_init_fails_when_observers_full);
    TT_RUN(test_window_raises_setup_network);
    TT_RUN(test_ap_errors_are_survived);
    TT_RUN(test_inputs_validated);
    TT_RUN(test_range_check_scans_for_the_network);
    TT_RUN(test_join_needs_no_scan);
    TT_RUN(test_join_starts_after_the_reply);
    TT_RUN(test_join_configures_station);
    TT_RUN(test_open_network_accepts_any_auth);
    TT_RUN(test_station_join_saves_closes_window_and_lights);
    TT_RUN(test_station_rejoined_after_reboot);
    TT_RUN(test_unconfirmed_join_not_saved);
    TT_RUN(test_wrong_password_reported);
    TT_RUN(test_disconnect_reasons_classified);
    TT_RUN(test_own_leave_ignored);
    TT_RUN(test_lost_link_retries_with_backoff);
    TT_RUN(test_station_save_failure_rolls_back);
    TT_RUN(test_ap_defaults_to_open_device_network);
    TT_RUN(test_ap_with_password_survives_reboot);
    TT_RUN(test_ap_storage_failure_changes_nothing);
    TT_RUN(test_ap_set_in_window_waits_for_close);
    TT_RUN(test_window_swaps_out_a_running_ap);
    TT_RUN(test_ap_clients_light_the_led);
    TT_RUN(test_ap_to_station_keeps_ap_until_lease);
    TT_RUN(test_forget_returns_to_none);
    TT_RUN(test_forget_storage_failure_reported);
    TT_RUN(test_back_to_back_changes_apply_in_order);
    TT_RUN(test_connect_error_survived);
    TT_RUN(test_setup_address_only_while_window_open);
    TT_RUN(test_rssi_only_when_connected);
})
