#include <string.h>

#include "tinytest.h"

#include "api.h"
#include "ports.h"

extern ports_event_cb_t g_fake_ports_cb;
extern port_mask_t      g_fake_ports_state;
extern ports_sm_err_t   g_fake_ports_set_ret;
extern esp_err_t        g_fake_ports_set_policies_ret;
extern esp_err_t        g_fake_ports_set_system_ret;
extern int              g_fake_ports_set_mask_calls;
extern int              g_fake_ports_set_port_calls;
extern int              g_fake_ports_toggle_calls;
extern int              g_fake_ports_all_on_calls;
extern int              g_fake_ports_all_off_calls;
extern int              g_fake_ports_set_policies_calls;
extern int              g_fake_ports_set_system_calls;
extern uint8_t          g_fake_ports_last_port;
extern bool             g_fake_ports_last_on;
extern port_mask_t      g_fake_ports_last_mask;
extern port_power_on_policy_t g_fake_ports_policies[PORTS_COUNT];
extern port_power_on_policy_t g_fake_ports_system_policy;
extern char      g_fake_config_name[];
extern esp_err_t g_fake_config_set_name_err;

#define EVENTS_MAX 8

static api_event_t s_a[EVENTS_MAX];
static int         s_a_len;
static int         s_b_len;

static void subscriber_a(const api_event_t *e) { s_a[s_a_len++] = *e; }
static void subscriber_b(const api_event_t *e) { (void)e; s_b_len++; }

static void reset(void) {
    g_fake_ports_cb = NULL;
    g_fake_ports_state = port_mask_zero();
    g_fake_ports_set_ret = PORTS_SM_OK;
    g_fake_ports_set_policies_ret = ESP_OK;
    g_fake_ports_set_system_ret = ESP_OK;
    g_fake_ports_set_mask_calls = g_fake_ports_set_port_calls = g_fake_ports_toggle_calls = 0;
    g_fake_ports_all_on_calls = g_fake_ports_all_off_calls = 0;
    g_fake_ports_set_policies_calls = g_fake_ports_set_system_calls = 0;
    memset(g_fake_ports_policies, 0, sizeof g_fake_ports_policies);
    g_fake_ports_system_policy = PORT_POLICY_OFF;
    s_a_len = s_b_len = 0;
    TT_ASSERT_EQ(api_init(), ESP_OK);
}

static void all_ports(port_power_on_policy_t out[PORTS_COUNT], port_power_on_policy_t p) {
    for (int i = 0; i < PORTS_COUNT; i++) out[i] = p;
}

static void test_init_takes_ports_feed(void) {
    reset();
    TT_ASSERT(g_fake_ports_cb != NULL);
}

static void test_port_ops_reach_ports(void) {
    reset();
    TT_ASSERT_EQ(api_port_set(2, true), API_OK);
    TT_ASSERT_EQ(g_fake_ports_last_port, 2);
    TT_ASSERT(g_fake_ports_last_on);
    TT_ASSERT_EQ(api_port_toggle(1), API_OK);
    TT_ASSERT_EQ(g_fake_ports_toggle_calls, 1);
    port_mask_t m = port_mask_zero();
    port_mask_put(&m, 0, true);
    TT_ASSERT_EQ(api_ports_apply(m), API_OK);
    TT_ASSERT(port_mask_get(&g_fake_ports_last_mask, 0));
    TT_ASSERT_EQ(api_ports_all(true), API_OK);
    TT_ASSERT_EQ(api_ports_all(false), API_OK);
    TT_ASSERT_EQ(g_fake_ports_all_on_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_all_off_calls, 1);
}

static void test_ports_get_reads_state(void) {
    reset();
    port_mask_put(&g_fake_ports_state, 3, true);
    port_mask_t m = api_ports_get();
    TT_ASSERT(port_mask_get(&m, 3));
}

static void test_errors_map(void) {
    reset();
    g_fake_ports_set_ret = PORTS_SM_ERR_PORT_RANGE;
    TT_ASSERT_EQ(api_port_set(9, true), API_ERR_BAD_ARG);
    g_fake_ports_set_ret = PORTS_SM_ERR_HARDWARE;
    TT_ASSERT_EQ(api_port_toggle(0), API_ERR_HARDWARE);
}

static void test_ports_event_fans_out(void) {
    reset();
    TT_ASSERT(api_subscribe(subscriber_a));
    TT_ASSERT(api_subscribe(subscriber_b));
    port_mask_t m = port_mask_zero();
    port_mask_put(&m, 1, true);
    g_fake_ports_cb(m);
    TT_ASSERT_EQ(s_a_len, 1);
    TT_ASSERT_EQ(s_b_len, 1);
    TT_ASSERT_EQ(s_a[0].kind, API_EVENT_PORTS);
    TT_ASSERT(port_mask_get(&s_a[0].ports, 1));
}

static void test_subscriber_list_full(void) {
    reset();
    for (int i = 0; i < API_MAX_SUBSCRIBERS; i++) TT_ASSERT(api_subscribe(subscriber_b));
    TT_ASSERT(!api_subscribe(subscriber_b));
}

static void test_policy_get(void) {
    reset();
    g_fake_ports_policies[0] = PORT_POLICY_ON;
    g_fake_ports_system_policy = PORT_POLICY_LAST_STATE;
    port_power_on_policy_t p[PORTS_COUNT];
    port_power_on_policy_t system;
    api_policy_get(p, &system);
    TT_ASSERT_EQ(p[0], PORT_POLICY_ON);
    TT_ASSERT_EQ(system, PORT_POLICY_LAST_STATE);
}

static void test_policy_set_persists_and_announces(void) {
    reset();
    api_subscribe(subscriber_a);
    port_power_on_policy_t p[PORTS_COUNT];
    all_ports(p, PORT_POLICY_INHERIT);
    TT_ASSERT_EQ(api_policy_set(p, PORT_POLICY_ON), API_OK);
    TT_ASSERT_EQ(g_fake_ports_policies[0], PORT_POLICY_INHERIT);
    TT_ASSERT_EQ(g_fake_ports_system_policy, PORT_POLICY_ON);
    TT_ASSERT_EQ(s_a_len, 1);
    TT_ASSERT_EQ(s_a[0].kind, API_EVENT_POLICY);
}

static void test_policy_rejected_before_any_write(void) {
    reset();
    api_subscribe(subscriber_a);
    port_power_on_policy_t p[PORTS_COUNT];
    all_ports(p, PORT_POLICY_OFF);
    TT_ASSERT_EQ(api_policy_set(p, PORT_POLICY_INHERIT), API_ERR_BAD_ARG);   // system can't inherit
    p[1] = (port_power_on_policy_t)4;
    TT_ASSERT_EQ(api_policy_set(p, PORT_POLICY_OFF), API_ERR_BAD_ARG);
    TT_ASSERT_EQ(g_fake_ports_set_policies_calls, 0);
    TT_ASSERT_EQ(g_fake_ports_set_system_calls, 0);
    TT_ASSERT_EQ(s_a_len, 0);
}

static void test_policy_storage_failure(void) {
    reset();
    api_subscribe(subscriber_a);
    port_power_on_policy_t p[PORTS_COUNT];
    all_ports(p, PORT_POLICY_OFF);
    g_fake_ports_policies[0] = PORT_POLICY_LAST_STATE;
    g_fake_ports_set_system_ret = ESP_FAIL;
    TT_ASSERT_EQ(api_policy_set(p, PORT_POLICY_ON), API_ERR_STORAGE);
    TT_ASSERT_EQ(g_fake_ports_policies[0], PORT_POLICY_LAST_STATE);   // the per-port half rolled back
    TT_ASSERT_EQ(s_a_len, 0);
}

extern int g_stub_sem_create_fail;

static void test_init_needs_its_rename_lock(void) {   // runs first: no earlier init made the lock
    g_stub_sem_create_fail = 1;
    TT_ASSERT_EQ(api_init(), ESP_ERR_NO_MEM);
    g_stub_sem_create_fail = 0;
}

static void test_name_set_clear_and_event(void) {
    reset();
    g_fake_config_name[0] = '\0';
    g_fake_config_set_name_err = ESP_OK;
    api_subscribe(subscriber_a);
    TT_ASSERT_EQ(api_name_set("Grow lights!", 5), API_OK);   // `len` bytes, no terminator needed
    char name[API_NAME_MAX + 1];
    api_name_get(name);
    TT_ASSERT(strcmp(name, "Grow ") == 0);
    TT_ASSERT_EQ(s_a_len, 1);
    TT_ASSERT_EQ(s_a[0].kind, API_EVENT_NAME);
    TT_ASSERT_EQ(api_name_set("", 0), API_OK);
    api_name_get(name);
    TT_ASSERT_EQ(name[0], '\0');
}

static void test_name_rejects_bad_text(void) {
    reset();
    g_fake_config_name[0] = '\0';
    g_fake_config_set_name_err = ESP_OK;
    api_subscribe(subscriber_a);
    TT_ASSERT_EQ(api_name_set("tab\there", 8), API_ERR_BAD_ARG);   // the text rules: test_utf8
    TT_ASSERT_EQ(api_name_set("123456789012345678901234567890123", 33), API_ERR_BAD_ARG);
    TT_ASSERT_EQ(api_name_set("12345678901234567890123456789012", 32), API_OK);
    g_fake_config_set_name_err = ESP_FAIL;
    TT_ASSERT_EQ(api_name_set("x", 1), API_ERR_STORAGE);
    TT_ASSERT_EQ(s_a_len, 1);                                   // only the one that landed
}

TT_MAIN({
    TT_RUN(test_init_needs_its_rename_lock);
    TT_RUN(test_init_takes_ports_feed);
    TT_RUN(test_name_set_clear_and_event);
    TT_RUN(test_name_rejects_bad_text);
    TT_RUN(test_port_ops_reach_ports);
    TT_RUN(test_ports_get_reads_state);
    TT_RUN(test_errors_map);
    TT_RUN(test_ports_event_fans_out);
    TT_RUN(test_subscriber_list_full);
    TT_RUN(test_policy_get);
    TT_RUN(test_policy_set_persists_and_announces);
    TT_RUN(test_policy_rejected_before_any_write);
    TT_RUN(test_policy_storage_failure);
})
