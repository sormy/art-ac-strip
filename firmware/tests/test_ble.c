#include <string.h>
#include <sdkconfig.h>
#include "tinytest.h"

#include "api.h"
#include "ble.h"
#include "ble_proto.h"
#include "debug.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "ports.h"
#include "wifi.h"

#include "esp_timer.h"
#include "host/ble_gap.h"
#include "host/ble_gatt.h"
#include "host/ble_hs.h"
#include "host/ble_store.h"
#include "os/os_mbuf.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

// stubs
extern const struct ble_gatt_svc_def *g_stub_registered_svcs;
extern struct ble_hs_cfg_stub ble_hs_cfg;
extern esp_err_t g_stub_nimble_init_err;
extern int  g_stub_gatts_count_err;
extern int  g_stub_add_svcs_err;
extern int  g_stub_notify_err;
extern int  g_stub_adv_set_fields_err;
extern int  g_stub_adv_start_err;
extern int  g_stub_update_params_err;
extern int  g_stub_infer_auto_err;
extern int  g_stub_notify_calls;
extern uint16_t g_stub_last_notify_len;
extern uint8_t  g_stub_last_notify_data[256];
extern int  g_stub_adv_start_calls;
extern uint8_t g_stub_last_adv_own_addr;
extern int  g_stub_terminate_calls;
extern int  g_stub_delete_peer_calls;
extern int  g_stub_store_write_rc;
extern int  g_stub_store_write_calls;
extern int  g_stub_store_read_rc;
extern union ble_store_value g_stub_store_read_val;
extern int  g_stub_unpair_oldest_calls;
extern int  g_stub_bonded_peers;
extern uint16_t g_stub_last_terminate_handle;
extern int  g_stub_update_params_calls;
extern int  g_stub_adv_active;
extern int  g_stub_mbuf_alloc_fail;
extern ble_gap_event_fn g_stub_gap_event_cb;
extern int  g_stub_adv_rsp_set_fields_calls;
extern uint8_t g_stub_last_adv_mfg[8];
extern uint8_t g_stub_last_adv_mfg_len;
extern int  g_stub_esp_timer_start_calls;
void ble_store_config_init(void);   // NimBLE default store; the stub re-registers the default write cb

// fakes
extern ports_event_cb_t g_fake_ports_cb;
extern wifi_status_t    g_fake_wifi_status;
extern wifi_result_t    g_fake_wifi_result;
extern char             g_fake_wifi_call[];
extern char             g_fake_wifi_ssid[];
extern char             g_fake_wifi_psk[];
void fake_wifi_reset(void);
extern port_mask_t      g_fake_ports_state;
extern ports_sm_err_t   g_fake_ports_set_ret;
extern esp_err_t        g_fake_ports_set_policies_ret;
extern int g_fake_ports_set_mask_calls, g_fake_ports_set_port_calls, g_fake_ports_toggle_calls;
extern int g_fake_ports_all_on_calls, g_fake_ports_all_off_calls, g_fake_ports_set_policies_calls;
extern port_mask_t g_fake_ports_last_mask;

#define M(v)  port_mask_from_u32((uint32_t)(v))
static uint32_t U(port_mask_t m) { return port_mask_lo32(&m); }
extern uint8_t  g_fake_ports_last_port;
extern bool     g_fake_ports_last_on;
extern port_power_on_policy_t g_fake_ports_policies[PORTS_COUNT];
extern port_power_on_policy_t g_fake_ports_system_policy;
extern int g_fake_ports_set_system_calls;
extern led_pattern_t g_fake_led_pattern;
extern void     fake_led_reset(void);
extern int      g_stub_svc_gatt_changed_calls;
extern uint16_t g_stub_svc_gatt_changed_start;
extern uint16_t g_stub_svc_gatt_changed_end;

extern const char  *g_fake_ota_version;
extern int g_fake_ota_begin_calls, g_fake_ota_write_calls, g_fake_ota_end_calls, g_fake_ota_abort_calls;
extern uint32_t g_fake_ota_last_total;
extern size_t   g_fake_ota_last_write_len;
extern ota_result_t g_fake_ota_begin_ret, g_fake_ota_write_ret, g_fake_ota_end_ret;
extern int g_stub_esp_restart_calls;
extern int g_fake_config_factory_reset_calls;
extern char      g_fake_config_name[];
extern esp_err_t g_fake_config_set_name_err;

enum { SVC_DIS = 0, SVC_CUSTOM = 1 };
enum { CHR_DIS_SERIAL = 0, CHR_DIS_FW_REV = 1 };
enum { CHR_PORTS = 0, CHR_POLICY = 1, CHR_OTA_CTRL = 2, CHR_OTA_DATA = 3, CHR_INFO = 4, CHR_NAME = 5, CHR_WIFI = 6,
       CHR_DEBUG = 7 };
#define PORTS_ATTR_HANDLE 1   // val_handles assigned in table order: ports, policy, debug
#define DEBUG_ATTR_HANDLE 3

extern int      g_fake_button_inject_calls;
extern uint32_t g_fake_button_inject_ms;
bool stub_esp_timer_fire(const char *name);

static const struct ble_gatt_chr_def *chr_at(int svc, int chr) {
    return &g_stub_registered_svcs[svc].characteristics[chr];
}

static int access(int svc, int chr, uint8_t op, const void *data, uint16_t len, struct os_mbuf *out) {
    const struct ble_gatt_chr_def *c = chr_at(svc, chr);
    struct os_mbuf in = {0};
    if (data && len) { memcpy(in.data, data, len); in.len = len; }
    struct ble_gatt_access_ctxt ctxt = { .op = op, .om = out ? out : &in };
    return c->access_cb(0, 0, &ctxt, c->arg);
}

static void deliver_gap(struct ble_gap_event *ev) { g_stub_gap_event_cb(ev, NULL); }

static void connect_with_handle(uint16_t h) {
    g_stub_adv_active = 0;
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_CONNECT,
                                .connect = { .status = 0, .conn_handle = h } };
    deliver_gap(&ev);
}
static void subscribe_ports(uint16_t h, bool on) {
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_SUBSCRIBE,
        .subscribe = { .conn_handle = h, .attr_handle = PORTS_ATTR_HANDLE,
                       .cur_notify = on ? 1 : 0 } };
    deliver_gap(&ev);
    g_stub_notify_calls = 0;   // discard the initial-value notify; tests below count changes only
}

static void reset_world(void) {
    g_stub_registered_svcs = NULL;
    g_stub_nimble_init_err = 0;
    g_stub_gatts_count_err = 0;
    g_stub_add_svcs_err = 0;
    g_stub_notify_err = 0;
    g_stub_adv_set_fields_err = 0;
    g_stub_adv_start_err = 0;
    g_stub_update_params_err = 0;
    g_stub_infer_auto_err = 0;
    g_stub_notify_calls = 0;
    g_stub_last_notify_len = 0;
    g_stub_adv_start_calls = 0;
    g_stub_last_adv_own_addr = 0xFF;
    g_stub_terminate_calls = 0;
    g_stub_conn_bonded = 1;   // default: a bonded controller; gate tests set 0 for a stranger
    g_stub_conn_find_err = 0; // default: the connection is live
    g_stub_last_terminate_handle = 0;
    g_stub_update_params_calls = 0;
    g_stub_adv_active = 0;
    g_stub_mbuf_alloc_fail = 0;
    g_stub_gap_event_cb = NULL;
    g_stub_adv_rsp_set_fields_calls = 0;
    g_stub_last_adv_mfg_len = 0;
    g_stub_esp_timer_start_calls = 0;

    g_fake_ports_cb = NULL;
    fake_wifi_reset();
    g_fake_ports_state = port_mask_zero();
    g_fake_ports_set_ret = PORTS_SM_OK;
    g_fake_ports_set_policies_ret = 0;
    g_fake_ports_set_mask_calls = g_fake_ports_set_port_calls = g_fake_ports_toggle_calls = 0;
    g_fake_ports_all_on_calls = g_fake_ports_all_off_calls = g_fake_ports_set_policies_calls = 0;
    g_fake_ports_last_mask = port_mask_zero(); g_fake_ports_last_port = 0;
    g_fake_ports_last_on = false;
    memset(g_fake_ports_policies, 0, sizeof g_fake_ports_policies);
    g_fake_ports_system_policy = PORT_POLICY_OFF;
    g_fake_ports_set_system_calls = 0;
    fake_led_reset();

    g_fake_ota_version = "1.2.3";
    g_fake_ota_begin_ret = OTA_RESULT_OK;
    g_fake_ota_write_ret = OTA_RESULT_OK;
    g_fake_ota_end_ret = OTA_RESULT_OK;
    g_fake_ota_begin_calls = g_fake_ota_write_calls = g_fake_ota_end_calls = g_fake_ota_abort_calls = 0;
    g_fake_ota_last_total = 0;
    g_fake_ota_last_write_len = 0;
    g_stub_esp_restart_calls = 0;
    g_fake_config_factory_reset_calls = 0;
    g_fake_config_name[0] = '\0';
    g_fake_config_set_name_err = 0;
    g_fake_button_inject_calls = 0;
    g_fake_button_inject_ms = 0;
    ble_hs_cfg.store_write_cb = NULL;   // so ble_init re-inits the bond store each test
    ble_hs_cfg.store_status_cb = NULL;
    ble_hs_cfg.store_read_cb = NULL;
    g_stub_store_write_rc = 0;
    g_stub_store_write_calls = 0;
    g_stub_store_read_rc = -1;
    memset(&g_stub_store_read_val, 0, sizeof g_stub_store_read_val);
    g_stub_unpair_oldest_calls = 0;
    g_stub_bonded_peers = 0;

    TT_ASSERT_EQ(api_init(), ESP_OK);
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT_EQ(ble_init("art-ac-strip-test"), ESP_OK);
}

// ---- init ----

static void test_init_registers_services_and_ports_cb(void) {
    reset_world();
    TT_ASSERT(g_stub_registered_svcs != NULL);
    TT_ASSERT(g_fake_ports_cb != NULL);
}

static void test_init_configures_just_works_bonding(void) {
    reset_world();
    TT_ASSERT_EQ(ble_hs_cfg.sm_sc, 1);
    TT_ASSERT_EQ(ble_hs_cfg.sm_mitm, 0);
    TT_ASSERT_EQ(ble_hs_cfg.sm_bonding, 0);   // closed until pairing window
    TT_ASSERT_EQ(ble_hs_cfg.sm_io_cap, BLE_HS_IO_NO_INPUT_OUTPUT);
}

static void test_init_propagates_nimble_error(void) {
    reset_world();
    g_stub_nimble_init_err = ESP_FAIL;
    TT_ASSERT_EQ(ble_init("x"), ESP_FAIL);
}

static void test_init_fails_when_gatts_count_fails(void) {
    reset_world();
    g_stub_gatts_count_err = -1;
    TT_ASSERT_EQ(ble_init("x"), ESP_FAIL);
}

static void test_init_fails_when_add_svcs_fails(void) {
    reset_world();
    g_stub_add_svcs_err = -1;
    TT_ASSERT_EQ(ble_init("x"), ESP_FAIL);
}

// ---- ports characteristic ----

static void test_ports_read_encodes_status(void) {
    reset_world();
    g_fake_ports_state = M(0x2A);
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT_EQ(out.len, BLE_PROTO_STATUS_LEN);
    TT_ASSERT_EQ(out.data[0], 0x2A);
}

static void test_ports_write_set_mask_dispatches(void) {
    reset_world();
    uint8_t buf[2] = {BLE_PROTO_OP_ALL_MASK, 0x05};   // ceil(N/8)=1 mask byte
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_set_mask_calls, 1);
    TT_ASSERT_EQ(U(g_fake_ports_last_mask), 0x05);
}

static void test_ports_write_port_on_off_dispatches(void) {
    reset_world();
    uint8_t on[2] = {BLE_PROTO_OP_PORT_ON, 3};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, on, 2, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_last_port, 3);
    TT_ASSERT(g_fake_ports_last_on);
    uint8_t off[2] = {BLE_PROTO_OP_PORT_OFF, 2};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, off, 2, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 2);
    TT_ASSERT_EQ(g_fake_ports_last_port, 2);
    TT_ASSERT(!g_fake_ports_last_on);
}

static void test_ports_write_toggle_and_all(void) {
    reset_world();
    uint8_t tg[2]  = {BLE_PROTO_OP_PORT_TOGGLE, 2};
    uint8_t on[1]  = {BLE_PROTO_OP_ALL_ON};    // op only
    uint8_t off[1] = {BLE_PROTO_OP_ALL_OFF};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, tg,  2, NULL), 0);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, on,  1, NULL), 0);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, off, 1, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_toggle_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_all_on_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_all_off_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_last_port, 2);
}

static void test_ports_write_bad_length(void) {
    reset_world();
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, 0};   // PORT_* wants 2 bytes; 1 is too short
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 1, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
}

static void test_ports_write_oversized(void) {
    reset_world();
    uint8_t buf[16] = {BLE_PROTO_OP_ALL_ON};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 16, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
}

static void test_ports_write_bad_op(void) {
    reset_world();
    uint8_t buf[2] = {0x00, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

static void test_ports_write_propagates_rejection(void) {
    reset_world();
    g_fake_ports_set_ret = PORTS_SM_ERR_PORT_RANGE;
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

// ---- info characteristic ----

static void test_info_read_encodes(void) {
    reset_world();
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_INFO, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT_EQ(out.len, BLE_PROTO_INFO_LEN);
    TT_ASSERT_EQ(out.data[0], BLE_PROTO_VERSION);   // contract version
    TT_ASSERT_EQ(out.data[1], PORTS_COUNT);         // port count
}

static void test_info_write_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_INFO, BLE_GATT_ACCESS_OP_WRITE_CHR, NULL, 0, NULL),
                 BLE_ATT_ERR_REQ_NOT_SUPPORTED);
}

static void test_wifi_setup_joins_the_network(void) {
    reset_world();
    const char wire[] = "\x07my homehunter22";
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_WRITE_CHR, wire, sizeof wire - 1, NULL), 0);
    TT_ASSERT(strcmp(g_fake_wifi_call, "join") == 0);
    TT_ASSERT(strcmp(g_fake_wifi_ssid, "my home") == 0);
    TT_ASSERT(strcmp(g_fake_wifi_psk, "hunter22") == 0);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_WRITE_CHR, "\x04open", 5, NULL), 0);
    TT_ASSERT(strcmp(g_fake_wifi_ssid, "open") == 0 && g_fake_wifi_psk[0] == '\0');   // an open network
}

static void test_wifi_setup_refusals(void) {
    struct { const char *wire; uint16_t len; wifi_result_t result; int att; } cases[] = {
        { "", 0, WIFI_OK, BLE_PROTO_ATT_REJECTED },                       // no length byte
        { "\x09home", 5, WIFI_OK, BLE_PROTO_ATT_REJECTED },              // ssid runs past the end
        { "\x21xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx", 34, WIFI_OK, BLE_PROTO_ATT_REJECTED },   // ssid 33 B
        { "\x04ho\0ehunter22", 13, WIFI_OK, BLE_PROTO_ATT_REJECTED },   // embedded nul
        { "\x04homeshort", 9, WIFI_ERR_BAD_ARG, BLE_PROTO_ATT_REJECTED },  // the join's own check
        { "\x04homehunter22", 12, WIFI_ERR_STORAGE, BLE_PROTO_ATT_UNLIKELY },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset_world();
        g_fake_wifi_result = cases[i].result;
        TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_WRITE_CHR, cases[i].wire, cases[i].len, NULL),
                     cases[i].att);
    }
    reset_world();
    char too_long[2 + WIFI_SSID_MAX + WIFI_PSK_MAX];
    memset(too_long, 'x', sizeof too_long);
    too_long[0] = 1;
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_WRITE_CHR, too_long, sizeof too_long, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
}

static void test_wifi_status_reads_state_and_address(void) {
    reset_world();
    g_fake_wifi_status.mode = WIFI_SM_MODE_STATION;
    g_fake_wifi_status.state = WIFI_SM_CONNECTED;
    g_fake_wifi_status.last_error = WIFI_SM_ERR_AUTH;
    const uint8_t addr[] = { 192, 168, 1, 208 };
    memcpy(&g_fake_wifi_status.ip, addr, sizeof addr);
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    const uint8_t want[] = { WIFI_SM_MODE_STATION, WIFI_SM_CONNECTED, WIFI_SM_ERR_AUTH, 192, 168, 1, 208 };
    TT_ASSERT(out.len == sizeof want && memcmp(out.data, want, sizeof want) == 0);
    g_stub_conn_bonded = 0;
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_WIFI, BLE_GATT_ACCESS_OP_WRITE_CHR, "\x04homehunter22", 12, NULL),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
}

// ---- power-on policy characteristic ----

static void test_name_round_trip(void) {
    reset_world();
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT_EQ(out.len, 0);                                   // unset reads empty
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_WRITE_CHR, "Grow lights", 11, NULL), 0);
    struct os_mbuf again = {0};
    access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &again);
    TT_ASSERT(again.len == 11 && memcmp(again.data, "Grow lights", 11) == 0);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_WRITE_CHR, "", 0, NULL), 0);
    TT_ASSERT_EQ(g_fake_config_name[0], '\0');                 // an empty write clears
}

static void test_name_write_errors(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_WRITE_CHR, "a\tb", 3, NULL), BLE_PROTO_ATT_REJECTED);
    char long_name[API_NAME_MAX + 1];
    memset(long_name, 'x', sizeof long_name);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_WRITE_CHR, long_name, sizeof long_name, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
    g_fake_config_set_name_err = ESP_FAIL;
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_NAME, BLE_GATT_ACCESS_OP_WRITE_CHR, "ok", 2, NULL), BLE_PROTO_ATT_UNLIKELY);
    TT_ASSERT_EQ(g_fake_config_name[0], '\0');
}

static void test_policy_read_encodes(void) {
    reset_world();
    g_fake_ports_policies[0] = PORT_POLICY_ON;        // port 0 = 01 (byte 1, bits 0-1)
    g_fake_ports_policies[5] = PORT_POLICY_INHERIT;   // port 5 = 11 (byte 2, bits 2-3)
    g_fake_ports_system_policy = PORT_POLICY_LAST_STATE;
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT_EQ(out.len, BLE_PROTO_POLICY_LEN);
    TT_ASSERT_EQ(out.data[0], PORT_POLICY_LAST_STATE);   // byte 0 = system policy
    TT_ASSERT_EQ(out.data[1], 0x01);                     // port 0 = ON
    TT_ASSERT_EQ(out.data[2], 0x0C);                     // port 5 = INHERIT
}

static void test_policy_write_dispatches(void) {
    reset_world();
    // system = LAST(2); ports 0..5 = ON,OFF,LAST,INHERIT,ON,LAST → packed 0xE1, 0x09
    uint8_t buf[3] = {0x02, 0xE1, 0x09};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 3, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_set_policies_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_set_system_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_system_policy, PORT_POLICY_LAST_STATE);
    TT_ASSERT_EQ(g_fake_ports_policies[3], PORT_POLICY_INHERIT);   // unpacked correctly
}

static void test_policy_write_bad_length(void) {
    reset_world();
    uint8_t buf[2] = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
}

static void test_policy_write_oversized(void) {
    reset_world();
    uint8_t buf[16] = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 16, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
}

static void test_policy_write_bad_value(void) {
    reset_world();
    uint8_t buf[3] = {3, 0, 0};   // byte 0 = Inherit (3) is invalid for the system policy
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 3, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

static void test_policy_write_propagates_config_error(void) {
    reset_world();
    g_fake_ports_set_policies_ret = ESP_FAIL;
    uint8_t buf[3] = {0, 0, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 3, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

// ---- serial number ----

static void test_serial_read_returns_name(void) {
    reset_world();
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_DIS, CHR_DIS_SERIAL, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT(out.len == strlen("art-ac-strip-test"));
    TT_ASSERT(memcmp(out.data, "art-ac-strip-test", out.len) == 0);
}

static void test_serial_write_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_DIS, CHR_DIS_SERIAL, BLE_GATT_ACCESS_OP_WRITE_CHR, NULL, 0, NULL),
                 BLE_ATT_ERR_REQ_NOT_SUPPORTED);
}

// ---- firmware revision + OTA ----------------------------------------------

static void test_fw_revision_read(void) {
    reset_world();
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_DIS, CHR_DIS_FW_REV, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT(out.len == strlen("1.2.3"));
    TT_ASSERT(memcmp(out.data, "1.2.3", out.len) == 0);
}

static void test_ota_begin_dispatches_with_size(void) {
    reset_world();
    uint8_t buf[5] = {OTA_OP_BEGIN, 0x40, 0x0D, 0x03, 0x00};   // total = 0x00030D40
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 5, NULL), 0);
    TT_ASSERT_EQ(g_fake_ota_begin_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_last_total, 0x00030D40u);
}

static void test_ota_begin_bad_length(void) {
    reset_world();
    uint8_t buf[3] = {OTA_OP_BEGIN, 0, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 3, NULL),
                 BLE_PROTO_ATT_INVALID_LEN);
}

static void test_ota_begin_rejection_propagates(void) {
    reset_world();
    g_fake_ota_begin_ret = OTA_RESULT_NO_SLOT;
    uint8_t buf[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 5, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

static void test_ota_end_dispatches(void) {
    reset_world();
    uint8_t buf[1] = {OTA_OP_END};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 1, NULL), 0);
    TT_ASSERT_EQ(g_fake_ota_end_calls, 1);
}

static void test_ota_abort_dispatches(void) {
    reset_world();
    uint8_t buf[1] = {OTA_OP_ABORT};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 1, NULL), 0);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);
}

static void test_ota_reboot_calls_restart(void) {
    reset_world();
    uint8_t buf[1] = {OTA_OP_REBOOT};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 1, NULL);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
}

static void test_ota_ctrl_bad_op(void) {
    reset_world();
    uint8_t buf[1] = {0x09};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 1, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

static void test_ota_ctrl_read_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, NULL),
                 BLE_ATT_ERR_REQ_NOT_SUPPORTED);
}

static void test_ota_begin_sets_double_blink_led(void) {
    reset_world();
    uint8_t buf[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 5, NULL);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_DOUBLE_BLINK);
}

static void test_ota_begin_failure_leaves_led(void) {
    reset_world();
    connect_with_handle(10);
    g_fake_ota_begin_ret = OTA_RESULT_NO_SLOT;
    uint8_t buf[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 5, NULL);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);   // rejected begin → no OTA indicator
}

static void test_ota_end_restores_connection_led(void) {
    reset_world();
    connect_with_handle(10);
    uint8_t begin[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, begin, 5, NULL);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_DOUBLE_BLINK);
    uint8_t end[1] = {OTA_OP_END};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, end, 1, NULL);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);
}

static void test_ota_aborted_when_flasher_disconnects(void) {
    reset_world();
    connect_with_handle(10);
    uint8_t begin[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, begin, 5, NULL);
    struct ble_gap_event d = { .type = BLE_GAP_EVENT_DISCONNECT,
        .disconnect = { .reason = 0, .conn = { .conn_handle = 10 } } };
    deliver_gap(&d);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);       // stale session + PM lock released
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_early_ota_end_still_aborts_on_disconnect(void) {
    reset_world();
    connect_with_handle(10);
    uint8_t begin[5] = {OTA_OP_BEGIN, 0x10, 0, 0, 0}, end[1] = {OTA_OP_END};
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, begin, 5, NULL);
    g_fake_ota_end_ret = OTA_RESULT_INCOMPLETE;
    access(SVC_CUSTOM, CHR_OTA_CTRL, BLE_GATT_ACCESS_OP_WRITE_CHR, end, 1, NULL);
    struct ble_gap_event d = { .type = BLE_GAP_EVENT_DISCONNECT,
        .disconnect = { .reason = 0, .conn = { .conn_handle = 10 } } };
    deliver_gap(&d);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);       // the half-sent image doesn't hold the slot
}

static void test_ota_data_dispatches(void) {
    reset_world();
    uint8_t chunk[200];
    memset(chunk, 0xAB, sizeof chunk);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_DATA, BLE_GATT_ACCESS_OP_WRITE_CHR, chunk, 200, NULL), 0);
    TT_ASSERT_EQ(g_fake_ota_write_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_last_write_len, 200);
}

static void test_ota_data_write_error_propagates(void) {
    reset_world();
    g_fake_ota_write_ret = OTA_RESULT_FLASH;
    uint8_t chunk[16] = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_OTA_DATA, BLE_GATT_ACCESS_OP_WRITE_CHR, chunk, 16, NULL),
                 BLE_PROTO_ATT_REJECTED);
}

// ---- notify ----

static void test_event_no_notify_without_subscription(void) {
    reset_world();
    connect_with_handle(10);
    g_fake_ports_cb(M(0x05));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_event_notifies_subscriber(void) {
    reset_world();
    connect_with_handle(10);
    subscribe_ports(10, true);
    g_fake_ports_cb(M(0x05));
    TT_ASSERT_EQ(g_stub_notify_calls, 1);
    TT_ASSERT_EQ(g_stub_last_notify_len, BLE_PROTO_STATUS_LEN);
    TT_ASSERT_EQ(g_stub_last_notify_data[0], 0x05);
}

static void test_subscribe_sends_initial_value(void) {
    reset_world();
    connect_with_handle(10);
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_SUBSCRIBE,
        .subscribe = { .conn_handle = 10, .attr_handle = PORTS_ATTR_HANDLE, .cur_notify = 1 } };
    deliver_gap(&ev);                                    // subscribing schedules the deferred initial push
    TT_ASSERT_EQ(g_stub_notify_calls, 1);
    TT_ASSERT_EQ(g_stub_last_notify_len, BLE_PROTO_STATUS_LEN);
}

static void subscribe_debug(uint16_t h) {
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_SUBSCRIBE,
        .subscribe = { .conn_handle = h, .attr_handle = DEBUG_ATTR_HANDLE, .cur_notify = 1 } };
    deliver_gap(&ev);
}

static const char *last_notify_str(void) {
    static char s[256];
    memcpy(s, g_stub_last_notify_data, g_stub_last_notify_len);
    s[g_stub_last_notify_len] = '\0';
    return s;
}

static void test_debug_subscribe_pushes_state_snapshot(void) {
    reset_world();
    connect_with_handle(10);
    g_stub_notify_calls = 0;
    subscribe_debug(10);
    TT_ASSERT_EQ(g_stub_notify_calls, 1);                          // snapshot arrives on subscribe
    TT_ASSERT(strstr(last_notify_str(), "led=SOLID") != NULL);
    TT_ASSERT(strstr(last_notify_str(), "window=closed") != NULL);
    TT_ASSERT(strstr(last_notify_str(), "conns=1") != NULL);
}

static void test_debug_unbonded_peer_may_subscribe(void) {
    reset_world();
    g_stub_conn_bonded = 0;                                        // open by design: tests watch bonding
    connect_with_handle(10);
    g_stub_notify_calls = 0;
    subscribe_debug(10);
    TT_ASSERT_EQ(g_stub_notify_calls, 1);
}

static void test_debug_notifies_on_window_change(void) {
    reset_world();
    connect_with_handle(10);
    subscribe_debug(10);
    g_stub_notify_calls = 0;
    pairing_open();
    TT_ASSERT_EQ(g_stub_notify_calls, 1);                          // one push per state change, deduped
    TT_ASSERT(strstr(last_notify_str(), "led=BREATHE") != NULL);
    TT_ASSERT(strstr(last_notify_str(), "window=open") != NULL);
}

static void test_debug_read_returns_state(void) {
    reset_world();
    connect_with_handle(10);
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_DEBUG, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT(out.len > 0);
    char line[64] = {0};
    memcpy(line, out.data, out.len < sizeof line - 1 ? out.len : sizeof line - 1);
    TT_ASSERT(strstr(line, "led=") != NULL);       // a read reflects live state — the reliable prime
    TT_ASSERT(strstr(line, "window=") != NULL);
    TT_ASSERT(strstr(line, "conns=1") != NULL);
}

static void test_debug_write_button_injects_hold(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_DEBUG, BLE_GATT_ACCESS_OP_WRITE_CHR, "button 1500", 11, NULL), 0);
    TT_ASSERT_EQ(g_fake_button_inject_calls, 1);
    TT_ASSERT_EQ(g_fake_button_inject_ms, 1500u);
}

static void test_debug_write_reboot_restarts(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_DEBUG, BLE_GATT_ACCESS_OP_WRITE_CHR, "reboot", 6, NULL), 0);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);   // the write response goes out first
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
}

static void test_debug_write_garbage_rejected(void) {
    reset_world();
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_DEBUG, BLE_GATT_ACCESS_OP_WRITE_CHR, "explode", 7, NULL),
                 BLE_PROTO_ATT_REJECTED);
    TT_ASSERT_EQ(g_fake_button_inject_calls, 0);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);
}

static void test_subscribe_before_connect_still_notifies(void) {
    reset_world();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_SUBSCRIBE,   // restored CCCD: SUBSCRIBE beats CONNECT
        .subscribe = { .conn_handle = 10, .attr_handle = PORTS_ATTR_HANDLE, .cur_notify = 1 } };
    deliver_gap(&ev);
    g_stub_notify_calls = 0;                 // discard the initial push
    g_fake_ports_cb(M(0x05));
    TT_ASSERT_EQ(g_stub_notify_calls, 1);    // conn tracked on first sight — notify flows
    connect_with_handle(10);                 // the late CONNECT must not re-slot or clear the subscription
    g_stub_notify_calls = 0;
    g_fake_ports_cb(M(0x02));
    TT_ASSERT_EQ(g_stub_notify_calls, 1);    // still exactly one target
}

static void test_unbonded_subscribe_gets_no_notify(void) {
    reset_world();
    g_stub_conn_bonded = 0;            // a stranger, window closed → can't read, so can't watch either
    connect_with_handle(10);
    subscribe_ports(10, true);         // CCCD write lands, but notify follows the read gate
    g_fake_ports_cb(M(0x05));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_event_dropped_after_disconnect(void) {
    reset_world();
    connect_with_handle(10);
    subscribe_ports(10, true);
    struct ble_gap_event d = { .type = BLE_GAP_EVENT_DISCONNECT,
        .disconnect = { .reason = 0, .conn = { .conn_handle = 10 } } };
    deliver_gap(&d);
    g_fake_ports_cb(M(0x05));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_event_refreshes_adv_status_byte(void) {
    reset_world();                       // on_sync already started advertising
    g_fake_ports_cb(M(0x07));
    TT_ASSERT_EQ(g_stub_last_adv_mfg_len, 4);   // FF FF <mode> <status> — ceil(N/8)=1 byte at N=6
    TT_ASSERT_EQ(g_stub_last_adv_mfg[2], 1);    // bonded test build
    TT_ASSERT_EQ(g_stub_last_adv_mfg[3], 0x07);
}

static void test_notify_survives_mbuf_alloc_fail(void) {
    reset_world();
    connect_with_handle(10);
    subscribe_ports(10, true);
    g_stub_mbuf_alloc_fail = 1;
    g_fake_ports_cb(M(0x01));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_notify_survives_send_error(void) {
    reset_world();
    connect_with_handle(10);
    subscribe_ports(10, true);
    g_stub_notify_err = -1;
    g_fake_ports_cb(M(0x01));
    TT_ASSERT_EQ(g_stub_notify_calls, 1);
}

// ---- advertising ----

static void test_advertises_name_and_status_in_primary(void) {
    reset_world();
    TT_ASSERT(g_stub_adv_start_calls >= 1);
    TT_ASSERT_EQ(g_stub_last_adv_mfg_len, 4);            // FF FF <mode> <status> — 1 status byte at N=6
    TT_ASSERT_EQ(g_stub_last_adv_mfg[0], 0xFF);
    TT_ASSERT_EQ(g_stub_last_adv_mfg[2], 1);            // mode byte: bonded test build
    TT_ASSERT_EQ(g_stub_adv_rsp_set_fields_calls, 0);   // name rides the primary advert, no scan response
}

static void test_on_sync_aborts_when_infer_auto_fails(void) {
    reset_world();
    g_stub_infer_auto_err = -1;
    int before = g_stub_adv_start_calls;
    ble_hs_cfg.sync_cb();
    TT_ASSERT_EQ(g_stub_adv_start_calls, before);
}

static void test_advert_flags_open_window(void) {
    reset_world();
    pairing_open();
    TT_ASSERT_EQ(g_stub_last_adv_mfg[2], 0x03);   // bonded | window open
    pairing_close("test");
    TT_ASSERT_EQ(g_stub_last_adv_mfg[2], 0x01);
}

static void test_on_sync_advertises_public_addr(void) {
    reset_world();                               // bonds key on the stable public identity address
    TT_ASSERT_EQ(g_stub_last_adv_own_addr, 0);   // 0 = public
}

static void test_on_sync_enables_address_resolution(void) {
    extern int g_stub_resolve_enabled;
    g_stub_resolve_enabled = -1;
    reset_world();                               // fires on_sync
    TT_ASSERT_EQ(g_stub_resolve_enabled, 1);     // resolve a bonded peer's RPA against its stored IRK
}

static void test_adv_set_fields_failure_aborts(void) {
    reset_world();
    g_stub_adv_active = 0;
    g_stub_adv_set_fields_err = -1;
    int before = g_stub_adv_start_calls;
    ble_hs_cfg.sync_cb();
    TT_ASSERT_EQ(g_stub_adv_start_calls, before);
}

static void test_adv_start_failure_does_not_mark_active(void) {
    reset_world();
    g_stub_adv_active = 0;
    g_stub_adv_start_err = -1;
    int before = g_stub_adv_start_calls;
    ble_hs_cfg.sync_cb();
    TT_ASSERT_EQ(g_stub_adv_start_calls, before);
}

// ---- LED connection state ----

static void test_on_sync_led_off_when_idle(void) {
    reset_world();
    g_fake_led_pattern = LED_SOLID;          // prove sync drives it back to the idle pattern
    ble_hs_cfg.sync_cb();
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_connect_sets_led_solid(void) {
    reset_world();
    connect_with_handle(10);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);
}

static void test_disconnect_back_to_led_off(void) {
    reset_world();
    connect_with_handle(10);
    struct ble_gap_event d = { .type = BLE_GAP_EVENT_DISCONNECT,
        .disconnect = { .reason = 0, .conn = { .conn_handle = 10 } } };
    deliver_gap(&d);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_relay_failure_latches_fast_blink(void) {
    reset_world();
    g_fake_ports_set_ret = PORTS_SM_ERR_HARDWARE;
    uint8_t mask[2] = { BLE_PROTO_OP_ALL_MASK, 0x01 };
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, mask, 2, NULL),
                 BLE_PROTO_ATT_REJECTED);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_FAST_BLINK);
}

static void test_fault_clears_on_reconnect(void) {
    reset_world();
    g_fake_ports_set_ret = PORTS_SM_ERR_HARDWARE;
    uint8_t mask[2] = { BLE_PROTO_OP_ALL_MASK, 0x01 };
    access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, mask, 2, NULL);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_FAST_BLINK);
    connect_with_handle(10);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_SOLID);   // working connection clears the fault
}

static void test_host_reset_latches_fast_blink(void) {
    reset_world();
    ble_hs_cfg.reset_cb(7);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_FAST_BLINK);
}

// ---- GATT-changed (re-discovery after a firmware update) ----

static void test_announce_gatt_change_indicates_full_range(void) {
    reset_world();
    int before = g_stub_svc_gatt_changed_calls;
    ble_announce_gatt_change();
    TT_ASSERT_EQ(g_stub_svc_gatt_changed_calls, before + 1);
    TT_ASSERT_EQ(g_stub_svc_gatt_changed_start, 1);
    TT_ASSERT_EQ(g_stub_svc_gatt_changed_end, 0xffff);
}

static void test_gatt_change_reasserts_on_resync(void) {
    reset_world();
    ble_announce_gatt_change();
    int before = g_stub_svc_gatt_changed_calls;
    ble_hs_cfg.sync_cb();                       // a host re-sync must re-announce
    TT_ASSERT_EQ(g_stub_svc_gatt_changed_calls, before + 1);
}

static void test_no_gatt_change_silent_on_sync(void) {
    reset_world();                             // ble_init clears the flag; sync fired with it false
    int before = g_stub_svc_gatt_changed_calls;
    ble_hs_cfg.sync_cb();
    TT_ASSERT_EQ(g_stub_svc_gatt_changed_calls, before);
}

// ---- pairing window ----

static void test_pairing_window_opens_bonding_and_breathes(void) {
    reset_world();
    pairing_open();
    TT_ASSERT(pairing_is_open());
    TT_ASSERT_EQ(ble_hs_cfg.sm_bonding, 1);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_BREATHE);
    TT_ASSERT(g_stub_esp_timer_start_calls >= 1);
}

static void test_pairing_timeout_closes_window(void) {
    reset_world();
    pairing_open();
    TT_ASSERT(stub_esp_timer_fire("pairing"));
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT_EQ(ble_hs_cfg.sm_bonding, 0);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_new_bond_closes_pairing_window(void) {
    reset_world();
    g_stub_conn_bonded = 1;                                     // the link is bonded after key exchange
    pairing_open();
    TT_ASSERT(pairing_is_open());
    union ble_store_value val = {0};
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_PEER_SEC, &val), 0);   // persist marks a NEW bond
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,                    // NimBLE fires this right
                                .enc_change = { .status = 0, .conn_handle = 1 } };   // after the persist
    deliver_gap(&ev);
    TT_ASSERT(!pairing_is_open());                            // enc_change on a freshly-persisted bond shuts it
    TT_ASSERT_EQ(ble_hs_cfg.sm_bonding, 0);
}

// Privacy setup re-registers the default store_write_cb after ble_init, which once dropped our wrapper and left
// the window stuck open on a real pair. on_sync must re-install it, so a bond after a re-sync still shuts it.
static void test_sync_reinstalls_store_wrapper(void) {
    reset_world();
    g_stub_conn_bonded = 1;
    ble_store_config_init();                                   // privacy clobbers our wrapper with the default
    ble_hs_cfg.sync_cb();                                      // the re-sync must wrap it again
    pairing_open();
    union ble_store_value val = {0};
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_PEER_SEC, &val), 0);
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,
                                .enc_change = { .status = 0, .conn_handle = 1 } };
    deliver_gap(&ev);
    TT_ASSERT(!pairing_is_open());                            // wrapper survived the clobber → window shuts
}

static void test_restore_keeps_pairing_window_open(void) {
    reset_world();
    pairing_open();
    struct ble_gap_event pc = { .type = BLE_GAP_EVENT_PARING_COMPLETE,    // a restore fires this too —
                                .pairing_complete = { .status = 0, .conn_handle = 1 } };
    deliver_gap(&pc);                                            // but persists no sec entry
    TT_ASSERT(pairing_is_open());                             // so the window stays open
    TT_ASSERT_EQ(g_fake_led_pattern, LED_BREATHE);
}

static void test_cccd_persist_keeps_pairing_window_open(void) {
    reset_world();
    pairing_open();
    union ble_store_value val = {0};
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_CCCD, &val), 0);   // a subscribe persists a CCCD
    TT_ASSERT(pairing_is_open());                            // CCCD is not a bond → window stays open
}

static void test_failed_bond_persist_keeps_window_open(void) {
    reset_world();
    pairing_open();
    g_stub_store_write_rc = BLE_HS_ENOMEM;                       // full pool: the persist fails
    union ble_store_value val = {0};
    TT_ASSERT(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_PEER_SEC, &val) != 0);
    TT_ASSERT(pairing_is_open());                               // nothing stored → window must not close
    g_stub_store_write_rc = 0;
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_PEER_SEC, &val), 0);   // the retry is admitted
}

static void test_sec_store_overflow_evicts_oldest_bond(void) {
    reset_world();
    struct ble_store_status_event ev = { .event_code = BLE_STORE_EVENT_OVERFLOW,
                                         .overflow = { .obj_type = BLE_STORE_OBJ_TYPE_PEER_SEC } };
    TT_ASSERT_EQ(ble_hs_cfg.store_status_cb(&ev, NULL), 0);      // slot freed → NimBLE retries the write
    TT_ASSERT_EQ(g_stub_unpair_oldest_calls, 1);
}

static void test_cccd_store_overflow_never_evicts_a_bond(void) {
    reset_world();
    struct ble_store_status_event ev = { .event_code = BLE_STORE_EVENT_OVERFLOW,
                                         .overflow = { .obj_type = BLE_STORE_OBJ_TYPE_CCCD } };
    TT_ASSERT(ble_hs_cfg.store_status_cb(&ev, NULL) != 0);       // descriptor dropped, bonds untouched
    TT_ASSERT_EQ(g_stub_unpair_oldest_calls, 0);
}

static void test_identical_cccd_persist_skips_flash_write(void) {
    reset_world();
    union ble_store_value val = {0};
    val.cccd.chr_val_handle = 21;
    val.cccd.flags = 1;
    g_stub_store_read_val = val;                     // store already holds exactly this entry
    g_stub_store_read_rc = 0;
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_CCCD, &val), 0);
    TT_ASSERT_EQ(g_stub_store_write_calls, 0);       // reconnect rewrite of the same value: no flash
}

static void test_changed_cccd_persist_writes(void) {
    reset_world();
    union ble_store_value stored = {0};
    stored.cccd.chr_val_handle = 21;                 // stored: notifications off
    g_stub_store_read_val = stored;
    g_stub_store_read_rc = 0;
    union ble_store_value val = stored;
    val.cccd.flags = 1;                              // new: notifications on
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_CCCD, &val), 0);
    TT_ASSERT_EQ(g_stub_store_write_calls, 1);
}

static void test_identical_csfc_persist_skips_flash_write(void) {
    reset_world();
    union ble_store_value val = {0};
    val.csfc.csfc[0] = 0x03;
    g_stub_store_read_val = val;
    g_stub_store_read_rc = 0;
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_CSFC, &val), 0);
    TT_ASSERT_EQ(g_stub_store_write_calls, 0);
}

static void test_sec_persist_never_deduped(void) {
    reset_world();
    pairing_open();
    union ble_store_value val = {0};
    g_stub_store_read_val = val;                     // even a byte-identical sec entry
    g_stub_store_read_rc = 0;
    TT_ASSERT_EQ(ble_hs_cfg.store_write_cb(BLE_STORE_OBJ_TYPE_PEER_SEC, &val), 0);
    TT_ASSERT_EQ(g_stub_store_write_calls, 1);       // keys always write, never deduped
}

static void test_bonded_reconnect_keeps_pairing_window(void) {
    reset_world();
    g_stub_conn_bonded = 1;                                      // an already-bonded peer reconnecting
    pairing_open();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,
                                .enc_change = { .status = 0, .conn_handle = 1 } };
    deliver_gap(&ev);                                            // re-encrypts but never re-pairs → no close
    TT_ASSERT(pairing_is_open());                             // window stays open for the new device
}

static void test_pairing_failure_keeps_pairing_window(void) {
    reset_world();
    pairing_open();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_PARING_COMPLETE,
                                .pairing_complete = { .status = 1, .conn_handle = 1 } };
    deliver_gap(&ev);                                           // pairing failed → leave the window open
    TT_ASSERT(pairing_is_open());
}

static void test_enc_change_failure_keeps_pairing_window(void) {
    reset_world();
    pairing_open();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,
                                .enc_change = { .status = 1, .conn_handle = 1 } };
    deliver_gap(&ev);                                             // pairing failed — leave it open
    TT_ASSERT(pairing_is_open());
}

static void test_out_of_window_pairing_not_terminated(void) {
    reset_world();                                            // window shut
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_PARING_COMPLETE,
                                .pairing_complete = { .status = 0, .conn_handle = 7 } };
    deliver_gap(&ev);                                         // outside the window the pair is non-bonding (bonded=0)
    TT_ASSERT_EQ(g_stub_terminate_calls, 0);                 // not dropped — strict control denies it via bonded=0; terminating would just loop
    TT_ASSERT(!pairing_is_open());                          // window stays shut
}

static void test_bonded_reconnect_survives_outside_window(void) {
    reset_world();                                             // window shut
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,
                                .enc_change = { .status = 0, .conn_handle = 7 } };
    deliver_gap(&ev);                                          // a bonded peer re-encrypts (no re-pair)
    TT_ASSERT_EQ(g_stub_terminate_calls, 0);                  // never dropped — reconnects without the window
}

static void test_unbonded_write_refused(void) {
    reset_world();
    g_stub_conn_bonded = 0;                                     // stranger, window shut
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 0);              // not even one write lands
}

static void test_window_open_unbonded_write_still_refused(void) {
    reset_world();
    g_stub_conn_bonded = 0;
    pairing_open();                                // the window enables bonding, not control
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);             // control needs a real bond, even in-window
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 0);
}

static void test_bonded_write_allowed(void) {
    reset_world();
    g_stub_conn_bonded = 1;                                    // a bonded peer controls freely
    uint8_t buf[2] = {BLE_PROTO_OP_PORT_ON, 0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_WRITE_CHR, buf, 2, NULL), 0);
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 1);
}

static void test_unbonded_read_refused(void) {
    reset_world();
    g_stub_conn_bonded = 0;                                    // stranger: reads are bonded too
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_PORTS, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_POLICY, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
    TT_ASSERT_EQ(access(SVC_CUSTOM, CHR_INFO, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out),
                 BLE_ATT_ERR_INSUFFICIENT_AUTHEN);
}

static void test_unbonded_dis_read_still_open(void) {
    reset_world();
    g_stub_conn_bonded = 0;                                    // DIS stays open for discovery before bonding
    struct os_mbuf out = {0};
    TT_ASSERT_EQ(access(SVC_DIS, CHR_DIS_FW_REV, BLE_GATT_ACCESS_OP_READ_CHR, NULL, 0, &out), 0);
    TT_ASSERT(out.len > 0);
}

static void test_bonds_persisted_to_nvs(void) {
    reset_world();                                             // ble_init wires the NVS bond store
    TT_ASSERT(ble_hs_cfg.store_write_cb != NULL);              // bonds are saved → survive a power-cycle
}

static void test_cancel_pairing_closes_window(void) {
    reset_world();
    pairing_open();
    pairing_close("cancelled");
    TT_ASSERT(!pairing_is_open());
    TT_ASSERT_EQ(ble_hs_cfg.sm_bonding, 0);
}

static void test_cancel_pairing_when_closed_is_noop(void) {
    reset_world();
    pairing_close("cancelled");   // window not open — must not crash
    TT_ASSERT(!pairing_is_open());
}

static void test_repeat_pairing_rebonds_only_in_window(void) {
    extern int g_stub_delete_peer_calls;
    reset_world();
    g_stub_delete_peer_calls = 0;
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_REPEAT_PAIRING,
                                .repeat_pairing = { .conn_handle = 1 } };

    // Window closed: keep the existing bond, refuse the re-pair.
    TT_ASSERT_EQ(g_stub_gap_event_cb(&ev, NULL), BLE_GAP_REPEAT_PAIRING_IGNORE);
    TT_ASSERT_EQ(g_stub_delete_peer_calls, 0);

    // Window open: drop the stale bond and retry so the re-pair completes idempotently.
    pairing_open();
    TT_ASSERT_EQ(g_stub_gap_event_cb(&ev, NULL), BLE_GAP_REPEAT_PAIRING_RETRY);
    TT_ASSERT_EQ(g_stub_delete_peer_calls, 1);
}

// ---- GAP plumbing ----

static void test_conn_update_req_overrides_central(void) {
    reset_world();
    struct ble_gap_upd_params p = { .itvl_min = 999, .itvl_max = 999,
                                    .latency = 5, .supervision_timeout = 999 };
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_CONN_UPDATE_REQ,
                                .conn_update_req = { .self_params = &p } };
    deliver_gap(&ev);
    TT_ASSERT(p.itvl_min != 999);
    TT_ASSERT_EQ(p.latency, 0);
}

static void test_full_slots_terminate_new_connection(void) {
    reset_world();
    uint16_t overflow = 10 + CONFIG_BT_NIMBLE_MAX_CONNECTIONS;
    for (uint16_t h = 10; h < overflow; h++) connect_with_handle(h);   // every slot full
    int before = g_stub_terminate_calls;
    connect_with_handle(overflow);                                     // one too many
    TT_ASSERT_EQ(g_stub_terminate_calls, before + 1);
    TT_ASSERT_EQ(g_stub_last_terminate_handle, overflow);
}

static void test_connect_sentinel_terminates(void) {
    reset_world();
    int before = g_stub_terminate_calls;
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_CONNECT,
        .connect = { .status = 0, .conn_handle = BLE_HS_CONN_HANDLE_NONE } };
    deliver_gap(&ev);
    TT_ASSERT_EQ(g_stub_terminate_calls, before + 1);
}

static void test_connect_no_live_conn_not_stored(void) {
    reset_world();
    g_stub_conn_find_err = 1;   // a truly-failed connect: no live connection for the handle
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_CONNECT,
        .connect = { .status = 1, .conn_handle = 7 } };
    deliver_gap(&ev);
    TT_ASSERT_EQ(g_stub_update_params_calls, 0);
}

static void test_connect_live_despite_error_status_stored(void) {
    // A peripheral's connect status is the read-remote-features result; a benign non-zero (BlueZ's
    // 0x1A) on a live link must still be tracked, or notify can never reach the central.
    reset_world();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_CONNECT,
        .connect = { .status = 26, .conn_handle = 7 } };
    deliver_gap(&ev);
    TT_ASSERT_EQ(g_stub_update_params_calls, 1);
}

static void test_connect_continues_when_update_params_fails(void) {
    reset_world();
    g_stub_update_params_err = -1;
    connect_with_handle(7);
    TT_ASSERT_EQ(g_stub_update_params_calls, 1);
}

static void test_disconnect_unknown_handle_noop(void) {
    reset_world();
    struct ble_gap_event d = { .type = BLE_GAP_EVENT_DISCONNECT,
        .disconnect = { .reason = 0, .conn = { .conn_handle = 99 } } };
    deliver_gap(&d);
    TT_ASSERT_EQ(g_stub_adv_active, 1);
}

static void test_subscribe_dead_handle_dropped(void) {
    reset_world();
    g_stub_conn_find_err = 1;   // no live connection behind the handle → don't track, don't notify
    subscribe_ports(99, true);
    g_stub_conn_find_err = 0;
    g_fake_ports_cb(M(0x01));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_subscribe_unknown_attr_ignored(void) {
    reset_world();
    connect_with_handle(10);
    struct ble_gap_event s = { .type = BLE_GAP_EVENT_SUBSCRIBE,
        .subscribe = { .conn_handle = 10, .attr_handle = 9999, .cur_notify = 1 } };
    deliver_gap(&s);
    g_fake_ports_cb(M(0x01));
    TT_ASSERT_EQ(g_stub_notify_calls, 0);
}

static void test_enc_change_event_no_crash(void) {
    reset_world();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_ENC_CHANGE,
        .enc_change = { .status = 0, .conn_handle = 10 } };
    deliver_gap(&ev);
}

static void test_mtu_event_no_crash(void) {
    reset_world();
    struct ble_gap_event ev = { .type = BLE_GAP_EVENT_MTU,
        .mtu = { .conn_handle = 10, .value = 247 } };
    deliver_gap(&ev);
}

TT_MAIN(
    TT_RUN(test_init_registers_services_and_ports_cb);
    TT_RUN(test_init_configures_just_works_bonding);
    TT_RUN(test_init_propagates_nimble_error);
    TT_RUN(test_init_fails_when_gatts_count_fails);
    TT_RUN(test_init_fails_when_add_svcs_fails);
    TT_RUN(test_ports_read_encodes_status);
    TT_RUN(test_ports_write_set_mask_dispatches);
    TT_RUN(test_ports_write_port_on_off_dispatches);
    TT_RUN(test_ports_write_toggle_and_all);
    TT_RUN(test_ports_write_bad_length);
    TT_RUN(test_ports_write_oversized);
    TT_RUN(test_ports_write_bad_op);
    TT_RUN(test_ports_write_propagates_rejection);
    TT_RUN(test_info_read_encodes);
    TT_RUN(test_info_write_rejected);
    TT_RUN(test_wifi_setup_joins_the_network);
    TT_RUN(test_wifi_setup_refusals);
    TT_RUN(test_wifi_status_reads_state_and_address);
    TT_RUN(test_name_round_trip);
    TT_RUN(test_name_write_errors);
    TT_RUN(test_policy_read_encodes);
    TT_RUN(test_policy_write_dispatches);
    TT_RUN(test_policy_write_bad_length);
    TT_RUN(test_policy_write_oversized);
    TT_RUN(test_policy_write_bad_value);
    TT_RUN(test_policy_write_propagates_config_error);
    TT_RUN(test_serial_read_returns_name);
    TT_RUN(test_serial_write_rejected);
    TT_RUN(test_fw_revision_read);
    TT_RUN(test_ota_begin_dispatches_with_size);
    TT_RUN(test_ota_begin_bad_length);
    TT_RUN(test_ota_begin_rejection_propagates);
    TT_RUN(test_ota_end_dispatches);
    TT_RUN(test_ota_abort_dispatches);
    TT_RUN(test_early_ota_end_still_aborts_on_disconnect);
    TT_RUN(test_ota_reboot_calls_restart);
    TT_RUN(test_ota_ctrl_bad_op);
    TT_RUN(test_ota_ctrl_read_rejected);
    TT_RUN(test_ota_begin_sets_double_blink_led);
    TT_RUN(test_ota_begin_failure_leaves_led);
    TT_RUN(test_ota_end_restores_connection_led);
    TT_RUN(test_ota_aborted_when_flasher_disconnects);
    TT_RUN(test_ota_data_dispatches);
    TT_RUN(test_ota_data_write_error_propagates);
    TT_RUN(test_event_no_notify_without_subscription);
    TT_RUN(test_event_notifies_subscriber);
    TT_RUN(test_subscribe_sends_initial_value);
    TT_RUN(test_debug_subscribe_pushes_state_snapshot);
    TT_RUN(test_debug_unbonded_peer_may_subscribe);
    TT_RUN(test_debug_notifies_on_window_change);
    TT_RUN(test_debug_read_returns_state);
    TT_RUN(test_debug_write_button_injects_hold);
    TT_RUN(test_debug_write_reboot_restarts);
    TT_RUN(test_debug_write_garbage_rejected);
    TT_RUN(test_subscribe_before_connect_still_notifies);
    TT_RUN(test_unbonded_subscribe_gets_no_notify);
    TT_RUN(test_event_dropped_after_disconnect);
    TT_RUN(test_event_refreshes_adv_status_byte);
    TT_RUN(test_notify_survives_mbuf_alloc_fail);
    TT_RUN(test_notify_survives_send_error);
    TT_RUN(test_advertises_name_and_status_in_primary);
    TT_RUN(test_on_sync_aborts_when_infer_auto_fails);
    TT_RUN(test_advert_flags_open_window);
    TT_RUN(test_on_sync_advertises_public_addr);
    TT_RUN(test_on_sync_enables_address_resolution);
    TT_RUN(test_adv_set_fields_failure_aborts);
    TT_RUN(test_adv_start_failure_does_not_mark_active);
    TT_RUN(test_on_sync_led_off_when_idle);
    TT_RUN(test_connect_sets_led_solid);
    TT_RUN(test_disconnect_back_to_led_off);
    TT_RUN(test_relay_failure_latches_fast_blink);
    TT_RUN(test_fault_clears_on_reconnect);
    TT_RUN(test_host_reset_latches_fast_blink);
    TT_RUN(test_announce_gatt_change_indicates_full_range);
    TT_RUN(test_gatt_change_reasserts_on_resync);
    TT_RUN(test_no_gatt_change_silent_on_sync);
    TT_RUN(test_pairing_window_opens_bonding_and_breathes);
    TT_RUN(test_pairing_timeout_closes_window);
    TT_RUN(test_new_bond_closes_pairing_window);
    TT_RUN(test_sync_reinstalls_store_wrapper);
    TT_RUN(test_restore_keeps_pairing_window_open);
    TT_RUN(test_cccd_persist_keeps_pairing_window_open);
    TT_RUN(test_failed_bond_persist_keeps_window_open);
    TT_RUN(test_sec_store_overflow_evicts_oldest_bond);
    TT_RUN(test_cccd_store_overflow_never_evicts_a_bond);
    TT_RUN(test_identical_cccd_persist_skips_flash_write);
    TT_RUN(test_changed_cccd_persist_writes);
    TT_RUN(test_identical_csfc_persist_skips_flash_write);
    TT_RUN(test_sec_persist_never_deduped);
    TT_RUN(test_bonded_reconnect_keeps_pairing_window);
    TT_RUN(test_pairing_failure_keeps_pairing_window);
    TT_RUN(test_enc_change_failure_keeps_pairing_window);
    TT_RUN(test_out_of_window_pairing_not_terminated);
    TT_RUN(test_bonded_reconnect_survives_outside_window);
    TT_RUN(test_unbonded_write_refused);
    TT_RUN(test_window_open_unbonded_write_still_refused);
    TT_RUN(test_bonded_write_allowed);
    TT_RUN(test_unbonded_read_refused);
    TT_RUN(test_unbonded_dis_read_still_open);
    TT_RUN(test_bonds_persisted_to_nvs);
    TT_RUN(test_cancel_pairing_closes_window);
    TT_RUN(test_cancel_pairing_when_closed_is_noop);
    TT_RUN(test_repeat_pairing_rebonds_only_in_window);
    TT_RUN(test_conn_update_req_overrides_central);
    TT_RUN(test_full_slots_terminate_new_connection);
    TT_RUN(test_connect_sentinel_terminates);
    TT_RUN(test_connect_no_live_conn_not_stored);
    TT_RUN(test_connect_live_despite_error_status_stored);
    TT_RUN(test_connect_continues_when_update_params_fails);
    TT_RUN(test_disconnect_unknown_handle_noop);
    TT_RUN(test_subscribe_dead_handle_dropped);
    TT_RUN(test_subscribe_unknown_attr_ignored);
    TT_RUN(test_enc_change_event_no_crash);
    TT_RUN(test_mtu_event_no_crash);
)
