#include <string.h>
#include "tinytest.h"
#include "ports.h"
#include "ports_sm.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern int     g_stub_xtaskcreate_fail;
extern int     g_stub_sem_create_fail;
extern void    stub_run_last_task_iterations(int n);

extern int      g_fake_relay_set_mask_calls;
extern port_mask_t g_fake_relay_last_mask;
extern esp_err_t g_fake_relay_set_mask_err;

extern port_power_on_policy_t g_fake_config_policies[PORTS_COUNT];
extern port_mask_t g_fake_config_last_state;
extern port_mask_t g_fake_config_last_state_written;
extern int       g_fake_config_set_last_state_calls;
extern int       g_fake_config_set_policies_calls;
extern esp_err_t g_fake_config_set_last_state_err;
extern port_power_on_policy_t g_fake_config_system_policy;
extern int       g_fake_config_set_system_calls;

#define M(v)  port_mask_from_u32((uint32_t)(v))
static uint32_t U(port_mask_t m) { return port_mask_lo32(&m); }

static port_mask_t g_event_mask;
static int         g_event_calls;
static void on_event(port_mask_t mask) { g_event_mask = mask; g_event_calls++; }

static void reset_world(void) {
    g_stub_xtaskcreate_fail = 0;
    g_stub_sem_create_fail  = 0;
    g_fake_relay_set_mask_calls = 0;
    g_fake_relay_last_mask = port_mask_zero();
    g_fake_relay_set_mask_err = ESP_OK;
    memset(g_fake_config_policies, 0, sizeof g_fake_config_policies);   // all OFF
    g_fake_config_last_state = port_mask_zero();
    g_fake_config_last_state_written = port_mask_zero();
    g_fake_config_set_last_state_calls = 0;
    g_fake_config_set_policies_calls = 0;
    g_fake_config_set_last_state_err = ESP_OK;
    g_fake_config_system_policy = PORT_POLICY_OFF;
    g_fake_config_set_system_calls = 0;
    g_event_mask = port_mask_zero();
    g_event_calls = 0;
    ports_set_event_cb(on_event);
    TT_ASSERT_EQ(ports_init(), ESP_OK);
}

static void test_init_applies_resolved_startup_state(void) {
    reset_world();
    g_fake_config_policies[0] = PORT_POLICY_ON;
    g_fake_config_policies[2] = PORT_POLICY_LAST_STATE;
    g_fake_config_last_state  = M(0x04);            // port 2 was on
    TT_ASSERT_EQ(ports_init(), ESP_OK);
    TT_ASSERT_EQ(U(g_fake_relay_last_mask), 0x05);  // ports 0 + 2
    TT_ASSERT_EQ(U(ports_get_state()), 0x05);
}

static void test_init_returns_no_mem_when_mutex_fails(void) {
    reset_world();
    g_stub_sem_create_fail = 1;
    TT_ASSERT_EQ(ports_init(), ESP_ERR_NO_MEM);
}

static void test_init_returns_no_mem_when_task_fails(void) {
    reset_world();
    g_stub_xtaskcreate_fail = 1;
    TT_ASSERT_EQ(ports_init(), ESP_ERR_NO_MEM);
}

static void test_init_propagates_relay_error(void) {
    reset_world();
    g_fake_relay_set_mask_err = ESP_FAIL;
    TT_ASSERT_EQ(ports_init(), ESP_FAIL);
}

static void test_set_port_drives_relay_and_emits(void) {
    reset_world();
    TT_ASSERT_EQ(ports_set_port(1, true), PORTS_SM_OK);
    TT_ASSERT_EQ(U(g_fake_relay_last_mask), 0x02);
    TT_ASSERT_EQ(g_event_calls, 1);
    TT_ASSERT_EQ(U(g_event_mask), 0x02);
}

static void test_set_port_no_change_no_emit(void) {
    reset_world();
    ports_set_port(1, true);
    int relay_before = g_fake_relay_set_mask_calls;
    int events_before = g_event_calls;
    TT_ASSERT_EQ(ports_set_port(1, true), PORTS_SM_OK);   // already on
    TT_ASSERT_EQ(g_fake_relay_set_mask_calls, relay_before);
    TT_ASSERT_EQ(g_event_calls, events_before);
}

static void test_set_port_out_of_range_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(ports_set_port(PORTS_COUNT, true), PORTS_SM_ERR_PORT_RANGE);
    TT_ASSERT_EQ(g_event_calls, 0);
}

static void test_toggle_and_masks(void) {
    reset_world();
    TT_ASSERT_EQ(ports_toggle(3), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_get_state()), 0x08);
    TT_ASSERT_EQ(ports_set_mask(M(0x40)), PORTS_SM_ERR_PORT_RANGE);   // bit 6
    TT_ASSERT_EQ(ports_all_on(), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_get_state()), 0x3F);
    TT_ASSERT_EQ(ports_all_off(), PORTS_SM_OK);
    TT_ASSERT_EQ(U(ports_get_state()), 0);
}

static void test_relay_failure_rolls_back(void) {
    reset_world();
    ports_set_port(0, true);
    g_fake_relay_set_mask_err = ESP_FAIL;
    int events_before = g_event_calls;
    TT_ASSERT_EQ(ports_set_port(1, true), PORTS_SM_ERR_HARDWARE);
    TT_ASSERT_EQ(U(ports_get_state()), 0x01);                // rolled back to before
    TT_ASSERT_EQ(g_event_calls, events_before);           // no emit on failure
}

static void test_init_resolves_inherit_ports_via_policy(void) {
    reset_world();
    g_fake_config_policies[0] = PORT_POLICY_INHERIT;
    g_fake_config_policies[1] = PORT_POLICY_INHERIT;
    g_fake_config_system_policy = PORT_POLICY_ON;        // system policy = ON
    TT_ASSERT_EQ(ports_init(), ESP_OK);
    TT_ASSERT_EQ(U(g_fake_relay_last_mask), 0x03);          // ports 0,1 inherit ON
    TT_ASSERT_EQ(U(ports_get_state()), 0x03);
}

static void test_set_system_policy_delegates(void) {
    reset_world();
    TT_ASSERT_EQ(ports_set_system_policy(PORT_POLICY_LAST_STATE), ESP_OK);
    TT_ASSERT_EQ(g_fake_config_set_system_calls, 1);
    TT_ASSERT_EQ(ports_get_system_policy(), PORT_POLICY_LAST_STATE);
}

static void test_policies_delegate_to_config(void) {
    reset_world();
    port_power_on_policy_t in[PORTS_COUNT] = {
        PORT_POLICY_ON, PORT_POLICY_LAST_STATE, PORT_POLICY_OFF,
        PORT_POLICY_OFF, PORT_POLICY_OFF, PORT_POLICY_OFF };
    TT_ASSERT_EQ(ports_set_policies(in), ESP_OK);
    TT_ASSERT_EQ(g_fake_config_set_policies_calls, 1);
    port_power_on_policy_t out[PORTS_COUNT];
    ports_get_policies(out);
    TT_ASSERT(memcmp(in, out, sizeof in) == 0);
}

static void test_commit_task_persists_dirty_state(void) {
    reset_world();
    g_fake_config_policies[0] = PORT_POLICY_LAST_STATE;   // a port reads last-state → persist it
    ports_set_port(0, true);                 // live = 0x01, committed = 0x00
    stub_run_last_task_iterations(1);
    TT_ASSERT_EQ(g_fake_config_set_last_state_calls, 1);
    TT_ASSERT_EQ(U(g_fake_config_last_state_written), 0x01);
}

static void test_commit_task_skips_clean_state(void) {
    reset_world();
    g_fake_config_policies[0] = PORT_POLICY_LAST_STATE;
    stub_run_last_task_iterations(1);        // live == committed == 0
    TT_ASSERT_EQ(g_fake_config_set_last_state_calls, 0);
}

static void test_commit_task_skips_without_last_state_policy(void) {
    reset_world();                           // all OFF, system OFF → nothing reads last-state
    ports_set_port(0, true);                 // changed, but no policy needs it persisted
    stub_run_last_task_iterations(1);
    TT_ASSERT_EQ(g_fake_config_set_last_state_calls, 0);
}

static void test_commit_task_survives_persist_error(void) {
    reset_world();
    g_fake_config_policies[0] = PORT_POLICY_LAST_STATE;
    ports_set_port(2, true);
    g_fake_config_set_last_state_err = ESP_FAIL;
    stub_run_last_task_iterations(1);
    TT_ASSERT_EQ(g_fake_config_set_last_state_calls, 1);
}

TT_MAIN(
    TT_RUN(test_init_applies_resolved_startup_state);
    TT_RUN(test_init_returns_no_mem_when_mutex_fails);
    TT_RUN(test_init_returns_no_mem_when_task_fails);
    TT_RUN(test_init_propagates_relay_error);
    TT_RUN(test_set_port_drives_relay_and_emits);
    TT_RUN(test_set_port_no_change_no_emit);
    TT_RUN(test_set_port_out_of_range_rejected);
    TT_RUN(test_toggle_and_masks);
    TT_RUN(test_relay_failure_rolls_back);
    TT_RUN(test_init_resolves_inherit_ports_via_policy);
    TT_RUN(test_set_system_policy_delegates);
    TT_RUN(test_policies_delegate_to_config);
    TT_RUN(test_commit_task_persists_dirty_state);
    TT_RUN(test_commit_task_skips_clean_state);
    TT_RUN(test_commit_task_skips_without_last_state_policy);
    TT_RUN(test_commit_task_survives_persist_error);
)
