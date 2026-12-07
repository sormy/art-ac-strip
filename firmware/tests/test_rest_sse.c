#include <stdarg.h>
#include <string.h>

#include "tinytest.h"

#include "api.h"
#include "debug.h"
#include "debug_log.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "pairing.h"
#include "ports.h"
#include "rest.h"
#include "rest_sse.h"

extern ports_event_cb_t       g_fake_ports_cb;
extern port_mask_t            g_fake_ports_state;
extern esp_err_t              g_fake_ports_set_policies_ret;
extern port_power_on_policy_t g_fake_ports_policies[PORTS_COUNT];
extern port_power_on_policy_t g_fake_ports_system_policy;
extern bool                   g_fake_wifi_on_setup;
void fake_wifi_reset(void);

#define DEVICE    "art-ac-strip-a1b2c3"
#define KEEPALIVE "rest_keepalive"
#define PORTS_EVENT(on) "event: ports\ndata: {\"on\":[" on "]}\n\n"
#define ALL_OFF   "false,false,false,false,false,false"
#define FIRST_ON  "true,false,false,false,false,false"

static void reset(void) {
    stub_httpd_reset();
    fake_wifi_reset();
    g_fake_ports_state = port_mask_zero();
    g_fake_ports_set_policies_ret = ESP_OK;
    memset(g_fake_ports_policies, 0, sizeof g_fake_ports_policies);
    g_fake_ports_system_policy = PORT_POLICY_OFF;
    g_stub_esp_timer_create_err = g_stub_esp_timer_periodic_err = ESP_OK;
    TT_ASSERT_EQ(api_init(), ESP_OK);
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(debug_log_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_OK);
}

static int open_stream(void) {
    stub_httpd_request(HTTP_GET, "/v1/events", NULL);
    return g_stub_httpd_last_fd;
}

static bool sent_has(int fd, const char *needle) { return strstr(stub_httpd_sent(fd), needle) != NULL; }

static void ports_change(uint32_t mask) {
    g_fake_ports_state = port_mask_from_u32(mask);
    g_fake_ports_cb(g_fake_ports_state);
}

static void test_open_sends_headers_and_snapshot(void) {
    reset();
    g_fake_ports_state = port_mask_from_u32(0x01);
    g_fake_ports_system_policy = PORT_POLICY_LAST_STATE;
    int fd = open_stream();
    const char *sent = stub_httpd_sent(fd);
    TT_ASSERT(strncmp(sent, "HTTP/1.1 200 OK\r\n", strlen("HTTP/1.1 200 OK\r\n")) == 0);
    TT_ASSERT(sent_has(fd, "Content-Type: text/event-stream\r\n"));
    TT_ASSERT(sent_has(fd, "\r\n\r\n" PORTS_EVENT(FIRST_ON) "event: policy\ndata: {\"system\":\"last\","));
    TT_ASSERT(strcmp(sent + strlen(sent) - 2, "\n\n") == 0);
}

static void test_changes_fan_out(void) {
    reset();
    int a = open_stream(), b = open_stream();
    ports_change(0x01);
    TT_ASSERT(sent_has(a, PORTS_EVENT(FIRST_ON)));
    TT_ASSERT(sent_has(b, PORTS_EVENT(FIRST_ON)));
    port_power_on_policy_t ports[PORTS_COUNT] = { PORT_POLICY_ON };
    TT_ASSERT_EQ(api_policy_set(ports, PORT_POLICY_ON), API_OK);
    TT_ASSERT(sent_has(a, "data: {\"system\":\"on\",\"ports\":[\"on\","));
    size_t before = strlen(stub_httpd_sent(a));
    TT_ASSERT_EQ(api_name_set("Desk", 4), API_OK);
    TT_ASSERT_EQ(strlen(stub_httpd_sent(a)), before);   // no frame carries the name
}

static void test_stream_cap(void) {
    reset();
    int first = open_stream();
    for (int i = 1; i < REST_SSE_MAX_STREAMS; i++) open_stream();
    stub_httpd_request(HTTP_GET, "/v1/events", NULL);
    TT_ASSERT(strcmp(g_stub_httpd_status, "503 Service Unavailable") == 0);
    TT_ASSERT(strstr(g_stub_httpd_body, "too_many_streams") != NULL);
    stub_httpd_client_gone(first);   // frees a slot
    int next = open_stream();
    TT_ASSERT(sent_has(next, PORTS_EVENT(ALL_OFF)));
}

static void test_dead_stream_dropped(void) {
    reset();
    int dead = open_stream(), live = open_stream();
    g_stub_httpd_dead_fd = dead;
    ports_change(0x01);
    TT_ASSERT_EQ(g_stub_httpd_closed_fd, dead);
    TT_ASSERT(sent_has(live, PORTS_EVENT(FIRST_ON)));
    g_stub_httpd_closed_fd = -1;
    ports_change(0x00);
    TT_ASSERT_EQ(g_stub_httpd_closed_fd, -1);   // no longer a stream
    for (int i = 1; i < REST_SSE_MAX_STREAMS; i++) open_stream();   // its slot is free again
    TT_ASSERT(sent_has(g_stub_httpd_last_fd, "event: policy"));
}

static void test_keepalive(void) {
    reset();
    int fd = open_stream();
    TT_ASSERT(stub_esp_timer_fire(KEEPALIVE));
    TT_ASSERT(sent_has(fd, "\n\n: keepalive\n\n"));
}

static void test_full_work_queue_loses_events_only(void) {
    reset();
    int fd = open_stream();
    g_stub_httpd_queue_err = ESP_FAIL;
    ports_change(0x01);
    TT_ASSERT(stub_esp_timer_fire(KEEPALIVE));
    TT_ASSERT(!sent_has(fd, PORTS_EVENT(FIRST_ON)));
    TT_ASSERT(!sent_has(fd, "keepalive"));
    g_stub_httpd_queue_err = ESP_OK;
    ports_change(0x01);
    TT_ASSERT(sent_has(fd, PORTS_EVENT(FIRST_ON)));
}

static void test_failed_snapshot_takes_no_slot(void) {
    reset();
    g_stub_httpd_send_err = -1;
    for (int i = 0; i <= REST_SSE_MAX_STREAMS; i++)
        TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/events", NULL), ESP_FAIL);
    g_stub_httpd_send_err = 0;
    int fd = open_stream();
    TT_ASSERT(sent_has(fd, "event: ports"));
}

static void test_refused_on_setup_network(void) {
    reset();
    g_fake_wifi_on_setup = true;
    stub_httpd_request(HTTP_GET, "/v1/events", NULL);
    TT_ASSERT(strcmp(g_stub_httpd_status, "403 Forbidden") == 0);
    TT_ASSERT_EQ(stub_httpd_sent(g_stub_httpd_last_fd)[0], '\0');
}

static void test_unknown_socket_close_ignored(void) {
    reset();
    int fd = open_stream();
    stub_httpd_client_gone(fd + 100);
    ports_change(0x01);
    TT_ASSERT(sent_has(fd, PORTS_EVENT(FIRST_ON)));
}

static void test_init_propagates_errors(void) {
    reset();
    for (int i = 0; i < API_MAX_SUBSCRIBERS; i++) api_subscribe(NULL);   // fills the list past rest's own
    stub_httpd_reset();
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_ERR_NO_MEM);
    esp_err_t *knobs[] = { &g_stub_esp_timer_create_err, &g_stub_esp_timer_periodic_err };
    for (size_t i = 0; i < sizeof knobs / sizeof knobs[0]; i++) {
        reset();
        TT_ASSERT_EQ(api_init(), ESP_OK);
        stub_httpd_reset();
        *knobs[i] = ESP_FAIL;
        TT_ASSERT_EQ(rest_init(DEVICE), ESP_FAIL);
    }
    g_stub_esp_timer_create_err = g_stub_esp_timer_periodic_err = ESP_OK;
}

static int open_uri(const char *uri) {
    stub_httpd_request(HTTP_GET, uri, NULL);
    return g_stub_httpd_last_fd;
}

static void log_line(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    g_stub_installed_hook(fmt, ap);
    va_end(ap);
}

static void drain(void) {
    while (debug_log_drain_step()) {}
}

static void test_debug_events(void) {
    reset();
    int fd = open_uri("/v1/events?include=debug"), plain = open_stream();
    TT_ASSERT(sent_has(fd, "event: debug\ndata: {\"led\":\"OFF\",\"window\":\"closed\"}\n\n"));
    pairing_open();
    TT_ASSERT(sent_has(fd, "event: debug\ndata: {\"led\":\"BREATHE\",\"window\":\"open\"}\n\n"));
    TT_ASSERT(!sent_has(plain, "event: debug"));
}

static void test_log_events(void) {
    reset();
    log_line("boot\n");
    int fd = open_uri("/v1/events?include=log,debug"), plain = open_stream();
    drain();
    TT_ASSERT(sent_has(fd, "event: log\ndata: boot\n\n"));   // the first log stream gets the backlog
    int late = open_uri("/v1/events?include=log");
    log_line("a\r\nb\n");
    log_line("tail");
    drain();
    TT_ASSERT(sent_has(fd, "event: log\ndata: a\ndata: b\ndata: tail\n\n"));   // CRs dropped, a line per data
    TT_ASSERT(sent_has(late, "data: a\n"));
    TT_ASSERT(!sent_has(late, "boot"));
    TT_ASSERT(!sent_has(plain, "event: log"));
}

static void test_log_backpressure_and_idle(void) {
    reset();
    int fd = open_uri("/v1/events?include=log");
    drain();
    g_stub_httpd_queue_err = ESP_FAIL;
    log_line("held\n");
    TT_ASSERT(!debug_log_drain_step());   // kept, not lost
    g_stub_httpd_queue_err = ESP_OK;
    drain();
    TT_ASSERT(sent_has(fd, "data: held\n"));
    stub_httpd_client_gone(fd);
    log_line("unheard\n");
    TT_ASSERT(!debug_log_drain_step());   // no log stream: the sink waits
}

static void test_include_is_validated(void) {
    const char *bad[] = { "/v1/events?include=log,nope", "/v1/events?include=LOG" };
    reset();
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) {
        stub_httpd_request(HTTP_GET, bad[i], NULL);
        TT_ASSERT(strcmp(g_stub_httpd_status, "400 Bad Request") == 0);
    }
    int fd = open_uri("/v1/events?since=0");   // other parameters are ignored
    TT_ASSERT(sent_has(fd, "event: ports"));
    TT_ASSERT(!sent_has(fd, "event: debug"));
}

TT_MAIN({
    TT_RUN(test_debug_events);
    TT_RUN(test_log_events);
    TT_RUN(test_log_backpressure_and_idle);
    TT_RUN(test_include_is_validated);
    TT_RUN(test_open_sends_headers_and_snapshot);
    TT_RUN(test_changes_fan_out);
    TT_RUN(test_stream_cap);
    TT_RUN(test_dead_stream_dropped);
    TT_RUN(test_keepalive);
    TT_RUN(test_full_work_queue_loses_events_only);
    TT_RUN(test_failed_snapshot_takes_no_slot);
    TT_RUN(test_refused_on_setup_network);
    TT_RUN(test_unknown_socket_close_ignored);
    TT_RUN(test_init_propagates_errors);
})
