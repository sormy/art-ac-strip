#include <string.h>
#include <sys/socket.h>

#include "api.h"
#include "debug.h"
#include "esp_http_server.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "ports.h"
#include "rest.h"
#include "tinytest.h"
#include "wifi.h"

extern wifi_status_t g_fake_wifi_status;
extern bool          g_fake_wifi_in_range;
extern wifi_result_t g_fake_wifi_result;
extern char          g_fake_wifi_call[];
extern char          g_fake_wifi_ssid[];
extern char          g_fake_wifi_psk[];
extern ota_result_t g_fake_ota_begin_ret, g_fake_ota_write_ret, g_fake_ota_end_ret;
extern int          g_fake_ota_begin_calls, g_fake_ota_write_calls, g_fake_ota_end_calls, g_fake_ota_abort_calls;
extern uint32_t     g_fake_ota_last_total;
extern bool          g_fake_wifi_on_setup;
extern uint32_t      g_fake_wifi_asked_ip;
void fake_wifi_reset(void);

extern port_mask_t            g_fake_ports_state;
extern ports_sm_err_t         g_fake_ports_set_ret;
extern esp_err_t              g_fake_ports_set_policies_ret;
extern int                    g_fake_ports_toggle_calls;
extern uint8_t                g_fake_ports_last_port;
extern bool                   g_fake_ports_last_on;
extern port_mask_t            g_fake_ports_last_mask;
extern port_power_on_policy_t g_fake_ports_policies[PORTS_COUNT];
extern port_power_on_policy_t g_fake_ports_system_policy;

#define DEVICE "art-ac-strip-a1b2c3"

extern char      g_fake_config_name[];
extern esp_err_t g_fake_config_set_name_err;

static void reset(void) {
    stub_httpd_reset();
    g_fake_config_name[0] = '\0';
    g_fake_config_set_name_err = ESP_OK;
    fake_wifi_reset();
    g_fake_ports_state = port_mask_zero();
    g_fake_ports_set_ret = PORTS_SM_OK;
    g_fake_ports_set_policies_ret = ESP_OK;
    g_fake_ports_toggle_calls = 0;
    g_fake_ota_begin_ret = g_fake_ota_write_ret = g_fake_ota_end_ret = OTA_RESULT_OK;
    g_fake_ota_begin_calls = g_fake_ota_write_calls = g_fake_ota_end_calls = g_fake_ota_abort_calls = 0;
    g_stub_esp_restart_calls = 0;
    TT_ASSERT_EQ(api_init(), ESP_OK);
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_OK);
}

static bool body_has(const char *needle) { return strstr(g_stub_httpd_body, needle) != NULL; }
static bool status_is(const char *status) { return strcmp(g_stub_httpd_status, status) == 0; }

static void test_info(void) {
    reset();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/info", NULL), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(strcmp(g_stub_httpd_type, "application/json") == 0);
    TT_ASSERT(body_has("\"id\":\"" DEVICE "\""));
    TT_ASSERT(body_has("\"ports\":6"));
    TT_ASSERT(body_has("\"firmware\":\"1.2.3\""));
    TT_ASSERT(body_has("\"name\":null"));
}

static void test_name_put_sets_and_clears(void) {
    reset();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/name", "{\"name\":\"Grow lights\"}"), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("\"name\":\"Grow lights\""));               // the reply is the new info
    stub_httpd_request(HTTP_GET, "/v1/info", NULL);
    TT_ASSERT(body_has("\"name\":\"Grow lights\""));
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/name", "{\"name\":null}"), ESP_OK);
    TT_ASSERT(body_has("\"name\":null"));
}

static void test_body_with_a_nul_is_rejected(void) {
    reset();
    static const char BODY[] = "{\"name\":\"a\"}\0trailing";
    TT_ASSERT_EQ(stub_httpd_request_len(HTTP_PUT, "/v1/name", BODY, sizeof BODY - 1), ESP_OK);
    TT_ASSERT(status_is("400 Bad Request"));
}

static void test_name_put_errors(void) {
    const char *bad[] = { "{\"name\":\"\"}", "{\"name\":\"a\\u0007b\"}", "{}", "{\"name\":\"123456789012345678901234567890123\"}" };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        reset();
        stub_httpd_request(HTTP_PUT, "/v1/name", bad[i]);
        TT_ASSERT(status_is("400 Bad Request"));
        TT_ASSERT(body_has("bad_request"));
    }
    reset();
    g_fake_config_set_name_err = ESP_FAIL;
    stub_httpd_request(HTTP_PUT, "/v1/name", "{\"name\":\"x\"}");
    TT_ASSERT(status_is("500 Internal Server Error"));
    TT_ASSERT(body_has("storage_failed"));
}

static void test_get_wifi(void) {
    reset();
    g_fake_wifi_status.state = WIFI_SM_RETRYING;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/wifi", NULL), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("\"state\":\"retrying\""));
}

typedef struct {
    const char *body;
    const char *call;
    const char *status;   // when the call succeeds
} put_case_t;

static void test_put_wifi_routes_by_mode(void) {
    put_case_t cases[] = {
        { "{\"mode\":\"station\",\"ssid\":\"home\",\"psk\":\"hunter22\"}", "join", "202 Accepted" },
        { "{\"mode\":\"ap\",\"ssid\":\"barn\",\"psk\":\"hunter22\"}", "ap", "200 OK" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        stub_httpd_request(HTTP_PUT, "/v1/wifi", cases[i].body);
        TT_ASSERT(strcmp(g_fake_wifi_call, cases[i].call) == 0);
        TT_ASSERT(status_is(cases[i].status));
        TT_ASSERT(body_has("\"mode\""));
        TT_ASSERT(strcmp(g_fake_wifi_psk, "hunter22") == 0);
    }
}

typedef struct {
    wifi_result_t result;
    const char   *status;
    const char   *error;
} result_case_t;

static void test_wifi_errors_map_to_http(void) {
    result_case_t cases[] = {
        { WIFI_ERR_BAD_ARG, "400 Bad Request", "\"error\":\"bad_request\"" },
        { WIFI_ERR_STORAGE, "500 Internal Server Error", "\"error\":\"storage_failed\"" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        g_fake_wifi_result = cases[i].result;
        stub_httpd_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"station\",\"ssid\":\"home\"}");
        TT_ASSERT(status_is(cases[i].status));
        TT_ASSERT(body_has(cases[i].error));
    }
}

static void test_put_wifi_refuses_a_network_out_of_range(void) {
    reset();
    g_fake_wifi_in_range = false;
    stub_httpd_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"station\",\"ssid\":\"home\"}");
    TT_ASSERT(status_is("404 Not Found"));
    TT_ASSERT(body_has("\"error\":\"ssid_not_found\""));
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
}

static void test_put_wifi_rejects_malformed(void) {
    reset();
    stub_httpd_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"station\",\"ssid\":1}");
    TT_ASSERT(status_is("400 Bad Request"));
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
}

static void test_put_wifi_rejects_oversize_body(void) {
    reset();
    char big[REST_BODY_MAX + 1];
    memset(big, ' ', sizeof big - 1);
    big[sizeof big - 1] = '\0';
    stub_httpd_request(HTTP_PUT, "/v1/wifi", big);
    TT_ASSERT(status_is("413 Payload Too Large"));
    TT_ASSERT(body_has("too_large"));
}

static void test_put_wifi_drops_on_recv_failure(void) {
    reset();
    g_stub_httpd_recv_err = -1;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"ap\"}"), ESP_FAIL);
    TT_ASSERT_EQ(g_stub_httpd_status[0], '\0');
}

static void test_delete_wifi(void) {
    reset();
    stub_httpd_request(HTTP_DELETE, "/v1/wifi", NULL);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(strcmp(g_fake_wifi_call, "forget") == 0);
    g_fake_wifi_result = WIFI_ERR_STORAGE;
    stub_httpd_request(HTTP_DELETE, "/v1/wifi", NULL);
    TT_ASSERT(status_is("500 Internal Server Error"));
}

static void test_get_ports(void) {
    reset();
    g_fake_ports_state = port_mask_from_u32(0x02);
    stub_httpd_request(HTTP_GET, "/v1/ports", NULL);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("{\"on\":[false,true,false,false,false,false]}"));
}

static void test_put_ports(void) {
    reset();
    stub_httpd_request(HTTP_PUT, "/v1/ports", "{\"on\":[true,true,false,false,false,true]}");
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(port_mask_lo32(&g_fake_ports_last_mask), 0x23);
    TT_ASSERT(body_has("\"on\":["));
    stub_httpd_request(HTTP_PUT, "/v1/ports", "{\"on\":[true]}");
    TT_ASSERT(status_is("400 Bad Request"));
}

static void test_put_port(void) {
    reset();
    stub_httpd_request(HTTP_PUT, "/v1/ports/5", "{\"on\":true}");
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ports_last_port, 5);
    TT_ASSERT(g_fake_ports_last_on);
    stub_httpd_request(HTTP_PUT, "/v1/ports/5", "{\"on\":\"yes\"}");
    TT_ASSERT(status_is("400 Bad Request"));
}

static void test_toggle_port(void) {
    reset();
    stub_httpd_request(HTTP_POST, "/v1/ports/0/toggle", NULL);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ports_toggle_calls, 1);
    TT_ASSERT_EQ(g_fake_ports_last_port, 0);
}

typedef struct {
    httpd_method_t method;
    const char    *uri;
} path_case_t;

static void test_bad_port_paths_are_not_found(void) {
    path_case_t cases[] = {
        { HTTP_PUT, "/v1/ports/6" },            // N = 6
        { HTTP_PUT, "/v1/ports/" },
        { HTTP_PUT, "/v1/ports/x" },
        { HTTP_PUT, "/v1/ports/-1" },
        { HTTP_PUT, "/v1/ports/1/toggle" },
        { HTTP_PUT, "/v1/ports/0001" },         // digit cap, no overflow
        { HTTP_POST, "/v1/ports/1" },
        { HTTP_POST, "/v1/ports/1/toggled" },
        { HTTP_POST, "/v1/ports/256/toggle" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        stub_httpd_request(cases[i].method, cases[i].uri, "{\"on\":true}");
        TT_ASSERT(status_is("404 Not Found"));
        TT_ASSERT(body_has("no_such_port"));
    }
    TT_ASSERT_EQ(g_fake_ports_toggle_calls, 0);
}

typedef struct {
    ports_sm_err_t err;
    const char    *status;
    const char    *code;
} ports_err_case_t;

static void test_port_errors_map_to_http(void) {
    ports_err_case_t cases[] = {
        { PORTS_SM_ERR_HARDWARE, "500 Internal Server Error", "hardware_failed" },
        { PORTS_SM_ERR_PORT_RANGE, "400 Bad Request", "bad_request" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        g_fake_ports_set_ret = cases[i].err;
        stub_httpd_request(HTTP_POST, "/v1/ports/1/toggle", NULL);
        TT_ASSERT(status_is(cases[i].status));
        TT_ASSERT(body_has(cases[i].code));
    }
}

#define POLICY_BODY(system) "{\"system\":\"" system "\",\"ports\":[\"on\",\"off\",\"last\",\"inherit\",\"off\",\"off\"]}"

static void test_policy_round_trip(void) {
    reset();
    stub_httpd_request(HTTP_PUT, "/v1/policy", POLICY_BODY("last"));
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ports_system_policy, PORT_POLICY_LAST_STATE);
    TT_ASSERT_EQ(g_fake_ports_policies[3], PORT_POLICY_INHERIT);
    stub_httpd_request(HTTP_GET, "/v1/policy", NULL);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(strcmp(g_stub_httpd_body, POLICY_BODY("last")) == 0);
}

static void test_policy_rejections(void) {
    reset();
    stub_httpd_request(HTTP_PUT, "/v1/policy", POLICY_BODY("inherit"));   // decodes, but api refuses
    TT_ASSERT(status_is("400 Bad Request"));
    stub_httpd_request(HTTP_PUT, "/v1/policy", "{\"system\":\"on\"}");
    TT_ASSERT(status_is("400 Bad Request"));
    g_fake_ports_set_policies_ret = ESP_FAIL;
    stub_httpd_request(HTTP_PUT, "/v1/policy", POLICY_BODY("on"));
    TT_ASSERT(status_is("500 Internal Server Error"));
    TT_ASSERT(body_has("storage_failed"));
}

static void test_control_bodies_checked(void) {
    const char *uris[] = { "/v1/ports", "/v1/ports/1", "/v1/policy" };
    for (size_t i = 0; i < sizeof uris / sizeof uris[0]; i++) {
        reset();
        char big[REST_BODY_MAX + 1];
        memset(big, ' ', sizeof big - 1);
        big[sizeof big - 1] = '\0';
        stub_httpd_request(HTTP_PUT, uris[i], big);
        TT_ASSERT(status_is("413 Payload Too Large"));
        g_stub_httpd_recv_err = -1;
        TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, uris[i], "{}"), ESP_FAIL);
    }
}

typedef struct {
    httpd_method_t method;
    const char    *uri;
    const char    *body;
} route_case_t;

static void test_setup_network_serves_no_control(void) {
    route_case_t control[] = {
        { HTTP_GET, "/v1/ports", NULL },
        { HTTP_PUT, "/v1/ports", "{\"on\":[true,true,true,true,true,true]}" },
        { HTTP_PUT, "/v1/ports/1", "{\"on\":true}" },
        { HTTP_POST, "/v1/ports/1/toggle", NULL },
        { HTTP_GET, "/v1/policy", NULL },
        { HTTP_PUT, "/v1/policy", POLICY_BODY("on") },
    };
    for (size_t i = 0; i < sizeof control / sizeof control[0]; i++) {
        reset();
        g_fake_wifi_on_setup = true;
        stub_httpd_request(control[i].method, control[i].uri, control[i].body);
        TT_ASSERT(status_is("403 Forbidden"));
        TT_ASSERT(body_has("setup_network"));
    }
    TT_ASSERT_EQ(g_fake_ports_toggle_calls, 0);
    route_case_t setup[] = { { HTTP_GET, "/v1/info", NULL }, { HTTP_GET, "/v1/wifi", NULL } };
    for (size_t i = 0; i < sizeof setup / sizeof setup[0]; i++) {
        stub_httpd_request(setup[i].method, setup[i].uri, setup[i].body);
        TT_ASSERT(status_is("200 OK"));
    }
}

static void test_setup_page_only_on_setup_network(void) {
    reset();
    stub_httpd_request(HTTP_GET, "/", NULL);
    TT_ASSERT(status_is("404 Not Found"));
    g_fake_wifi_on_setup = true;
    stub_httpd_request(HTTP_GET, "/", NULL);
    TT_ASSERT_EQ(strcmp(g_stub_httpd_type, "text/html"), 0);
    TT_ASSERT(body_has("<!DOCTYPE html>"));
}

static void test_unknown_path_sends_setup_network_to_the_page(void) {
    const char *probes[] = { "/generate_204", "/hotspot-detect.html", "/connecttest.txt", "/v2/anything" };
    for (size_t i = 0; i < sizeof probes / sizeof probes[0]; i++) {
        reset();
        stub_httpd_request(HTTP_GET, probes[i], NULL);
        TT_ASSERT(status_is("404 Not Found"));
        TT_ASSERT_EQ(g_stub_httpd_location[0], '\0');
        g_fake_wifi_on_setup = true;
        stub_httpd_request(HTTP_GET, probes[i], NULL);
        TT_ASSERT(status_is("302 Found"));
        TT_ASSERT_EQ(strcmp(g_stub_httpd_location, "http://192.168.4.1/"), 0);
    }
}

typedef struct {
    int      family;
    int      sockname_err;
    uint32_t want;
} addr_case_t;

static void test_local_address_reported(void) {
    addr_case_t cases[] = {
        { AF_INET, 0, 0x0104a8c0u },
        { AF_INET6, 0, 0x0104a8c0u },        // v4-mapped
        { AF_UNIX, 0, WIFI_ADDR_UNKNOWN },
        { AF_INET, -1, WIFI_ADDR_UNKNOWN },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        g_stub_httpd_local_family = cases[i].family;
        g_stub_httpd_local_ip = 0x0104a8c0u;
        g_stub_httpd_sockname_err = cases[i].sockname_err;
        stub_httpd_request(HTTP_GET, "/v1/ports", NULL);
        TT_ASSERT_EQ(g_fake_wifi_asked_ip, cases[i].want);
        TT_ASSERT(status_is("200 OK"));
    }
}

extern led_pattern_t g_fake_led_pattern;
void fake_led_reset(void);

static bool s_blinked;
static void watch_led(led_pattern_t p) { s_blinked |= p == LED_DOUBLE_BLINK; }

static void watch_reset(void) {
    fake_led_reset();
    s_blinked = false;
    led_set_observer(watch_led);
}

#define IMAGE "0123456789abcdef0123456789abcdef"   // 32 B; the stub feeds it 7 B at a time

static void test_ota_streams_and_stages(void) {
    reset();
    watch_reset();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("\"staged\":true"));
    TT_ASSERT_EQ(g_fake_ota_last_total, 32);
    TT_ASSERT_EQ(g_fake_ota_write_calls, 5);   // ceil(32 / 7)
    TT_ASSERT_EQ(g_fake_ota_end_calls, 1);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);   // staged, not booted
    TT_ASSERT(s_blinked);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

typedef struct {
    ota_result_t *knob;
    ota_result_t  result;
    const char   *status;
    const char   *code;
} ota_case_t;

static void test_ota_errors_map_to_http(void) {
    ota_case_t cases[] = {
        { &g_fake_ota_begin_ret, OTA_RESULT_BUSY, "409 Conflict", "ota_busy" },
        { &g_fake_ota_begin_ret, OTA_RESULT_BAD_SIZE, "413 Payload Too Large", "too_large" },
        { &g_fake_ota_begin_ret, OTA_RESULT_NO_SLOT, "500 Internal Server Error", "no_ota_slot" },
        { &g_fake_ota_end_ret, OTA_RESULT_VALIDATE, "400 Bad Request", "bad_image" },
        { &g_fake_ota_write_ret, OTA_RESULT_VALIDATE, "400 Bad Request", "bad_image" },
        { &g_fake_ota_end_ret, OTA_RESULT_INCOMPLETE, "500 Internal Server Error", "flash_failed" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        reset();
        *cases[i].knob = cases[i].result;
        stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE);
        TT_ASSERT(status_is(cases[i].status));
        TT_ASSERT(body_has(cases[i].code));
    }
}

static void test_ota_write_failure_aborts_and_replies(void) {
    reset();
    watch_reset();
    g_fake_ota_write_ret = OTA_RESULT_FLASH;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);   // httpd drains the rest
    TT_ASSERT(status_is("500 Internal Server Error"));
    TT_ASSERT_EQ(g_fake_ota_write_calls, 1);   // stops at the first failure
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_end_calls, 0);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_ota_cut_upload_aborts(void) {
    reset();
    watch_reset();
    g_stub_httpd_recv_err = -1;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_FAIL);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_end_calls, 0);
    TT_ASSERT_EQ(g_fake_led_pattern, LED_OFF);
}

static void test_ota_rides_out_a_stall(void) {
    reset();
    watch_reset();
    g_stub_httpd_recv_timeouts = 2;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ota_end_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 0);
}

static void test_ota_drops_a_client_that_never_resumes(void) {
    reset();
    watch_reset();
    g_stub_httpd_recv_err = HTTPD_SOCK_ERR_TIMEOUT;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_FAIL);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_end_calls, 0);
}

static void test_reboot_after_reply(void) {
    reset();
    stub_httpd_request(HTTP_POST, "/v1/reboot", NULL);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("rebooting"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);
    TT_ASSERT(stub_esp_timer_fire("rest_reboot"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
}

static void test_ota_and_reboot_refused_on_setup_network(void) {
    const char *uris[] = { "/v1/ota", "/v1/reboot" };
    for (size_t i = 0; i < sizeof uris / sizeof uris[0]; i++) {
        reset();
        g_fake_wifi_on_setup = true;
        stub_httpd_request(HTTP_POST, uris[i], IMAGE);
        TT_ASSERT(status_is("403 Forbidden"));
    }
    TT_ASSERT_EQ(g_fake_ota_begin_calls, 0);
}

static void test_init_propagates_errors(void) {
    stub_httpd_reset();
    g_stub_httpd_start_err = ESP_FAIL;
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_FAIL);
    stub_httpd_reset();
    g_stub_httpd_register_err = ESP_ERR_NO_MEM;
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_ERR_NO_MEM);
}

extern int      g_fake_button_inject_calls;
extern uint32_t g_fake_button_inject_ms;

static void test_debug_state(void) {
    reset();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/debug", NULL), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(strcmp(g_stub_httpd_body, "{\"led\":\"OFF\",\"window\":\"closed\"}") == 0);
    g_fake_wifi_on_setup = true;   // a test hook works wherever the strip is reachable
    pairing_open();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/debug", NULL), ESP_OK);
    TT_ASSERT(body_has("\"window\":\"open\""));
}

static void test_debug_commands(void) {
    reset();
    g_fake_button_inject_calls = 0;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/debug", "{\"command\":\"button 1500\"}"), ESP_OK);
    TT_ASSERT(status_is("200 OK") && body_has("\"led\":"));
    TT_ASSERT_EQ(g_fake_button_inject_ms, 1500u);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/debug", "{\"command\":\"reboot\"}"), ESP_OK);
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 0);   // the reply goes out first
    TT_ASSERT(stub_esp_timer_fire("debug"));
    TT_ASSERT_EQ(g_stub_esp_restart_calls, 1);
    const char *bad[] = { "{\"command\":\"explode\"}", "{\"cmd\":\"reboot\"}", "reboot" };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/debug", bad[i]), ESP_OK);
        TT_ASSERT(status_is("400 Bad Request") && body_has("bad_request"));
    }
    TT_ASSERT_EQ(g_fake_button_inject_calls, 1);
}

static void test_debug_command_failures(void) {
    reset();
    g_stub_esp_timer_once_err = ESP_ERR_INVALID_STATE;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/debug", "{\"command\":\"reboot\"}"), ESP_OK);
    TT_ASSERT(status_is("409 Conflict") && body_has("action_pending"));
    g_stub_esp_timer_once_err = ESP_FAIL;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/debug", "{\"command\":\"reboot\"}"), ESP_OK);
    TT_ASSERT(status_is("500 Internal Server Error"));
    g_stub_esp_timer_once_err = ESP_OK;
}

static void test_events_refuse_includes_this_build_lacks(void) {
    reset();
    stub_httpd_request(HTTP_GET, "/v1/events?include=log", NULL);   // logs aren't in this build
    TT_ASSERT(status_is("400 Bad Request") && body_has("bad_request"));
}

TT_MAIN({
    TT_RUN(test_debug_state);
    TT_RUN(test_debug_commands);
    TT_RUN(test_debug_command_failures);
    TT_RUN(test_events_refuse_includes_this_build_lacks);
    TT_RUN(test_info);
    TT_RUN(test_name_put_sets_and_clears);
    TT_RUN(test_name_put_errors);
    TT_RUN(test_get_wifi);
    TT_RUN(test_put_wifi_routes_by_mode);
    TT_RUN(test_wifi_errors_map_to_http);
    TT_RUN(test_put_wifi_refuses_a_network_out_of_range);
    TT_RUN(test_put_wifi_rejects_malformed);
    TT_RUN(test_put_wifi_rejects_oversize_body);
    TT_RUN(test_put_wifi_drops_on_recv_failure);
    TT_RUN(test_delete_wifi);
    TT_RUN(test_get_ports);
    TT_RUN(test_put_ports);
    TT_RUN(test_put_port);
    TT_RUN(test_toggle_port);
    TT_RUN(test_bad_port_paths_are_not_found);
    TT_RUN(test_port_errors_map_to_http);
    TT_RUN(test_policy_round_trip);
    TT_RUN(test_policy_rejections);
    TT_RUN(test_control_bodies_checked);
    TT_RUN(test_setup_network_serves_no_control);
    TT_RUN(test_setup_page_only_on_setup_network);
    TT_RUN(test_unknown_path_sends_setup_network_to_the_page);
    TT_RUN(test_local_address_reported);
    TT_RUN(test_ota_streams_and_stages);
    TT_RUN(test_ota_errors_map_to_http);
    TT_RUN(test_ota_write_failure_aborts_and_replies);
    TT_RUN(test_ota_cut_upload_aborts);
    TT_RUN(test_ota_rides_out_a_stall);
    TT_RUN(test_ota_drops_a_client_that_never_resumes);
    TT_RUN(test_reboot_after_reply);
    TT_RUN(test_ota_and_reboot_refused_on_setup_network);
    TT_RUN(test_body_with_a_nul_is_rejected);
    TT_RUN(test_init_propagates_errors);
})
