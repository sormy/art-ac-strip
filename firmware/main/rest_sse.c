#include "rest_sse.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <esp_check.h>
#include <esp_log.h>
#include <esp_timer.h>
#include <sdkconfig.h>

#include "api.h"
#include "debug.h"
#include "debug_log.h"
#include "led.h"
#include "pairing.h"
#include "rest_json.h"
#include "timer_util.h"

#if CONFIG_APP_DEBUG_LOGS
#define LOG_EVENTS true
#else
#define LOG_EVENTS false
#endif
#if CONFIG_APP_DEBUG_HOOKS
#define DEBUG_EVENTS true
#else
#define DEBUG_EVENTS false
#endif

#define NO_STREAM     (-1)
#define FRAME_TAIL    "\n\n"
#define FRAME_MAX     (REST_JSON_MAX + sizeof "event: policy\ndata: " FRAME_TAIL)
#define LOG_HEAD      "event: log\n"
#define LOG_DATA      "data: "
#define KEEPALIVE     ": keepalive\n\n"
#define QUERY_MAX     64
#define INCLUDE_KEY   "include"
#define INCLUDE_SEP   ","
#define INCLUDE_LOG   "log"
#define INCLUDE_DEBUG "debug"
#define HEADERS                                                                                        \
    "HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nCache-Control: no-cache\r\n\r\n"

typedef enum { FRAME_PORTS, FRAME_POLICY, FRAME_DEBUG } frame_t;

// What a stream gets beyond ports and policy; a frame goes to the streams whose extras cover its own.
typedef enum { EXTRA_NONE = 0, EXTRA_LOG = 1 << 0, EXTRA_DEBUG = 1 << 1 } extras_t;

typedef struct {
    int      fd;
    extras_t extras;
} stream_t;

static const char *TAG = "sse";

static httpd_handle_t     s_server;
static stream_t           s_streams[REST_SSE_MAX_STREAMS];
static esp_timer_handle_t s_keepalive;
#if CONFIG_APP_DEBUG_LOGS
static int                s_log_sink;
#endif

static bool encode_json(frame_t frame, char *json, size_t room) {
    switch (frame) {
    case FRAME_PORTS: {
        port_mask_t mask = api_ports_get();
        return rest_json_ports(&mask, json, room);
    }
    case FRAME_POLICY: {
        port_power_on_policy_t ports[PORTS_COUNT], system;
        api_policy_get(ports, &system);
        return rest_json_policy(ports, system, json, room);
    }
    default:
        return rest_json_debug(led_pattern_name(led_current()), pairing_is_open(), json, room);
    }
}

// "event: <kind>\ndata: <current state as JSON>\n\n" into out; its length, 0 if it doesn't fit.
static size_t encode(frame_t frame, char *out, size_t cap) {
    static const char *const NAMES[] = { [FRAME_PORTS] = "ports", [FRAME_POLICY] = "policy", [FRAME_DEBUG] = "debug" };
    int head = snprintf(out, cap, "event: %s\ndata: ", NAMES[frame]);
    char *json = out + head;
    if (!encode_json(frame, json, cap - (size_t)head - strlen(FRAME_TAIL))) return 0;
    size_t len = (size_t)head + strlen(json);
    memcpy(out + len, FRAME_TAIL, strlen(FRAME_TAIL));
    return len + strlen(FRAME_TAIL);
}

static int free_slot(void) {
    for (int i = 0; i < REST_SSE_MAX_STREAMS; i++)
        if (s_streams[i].fd == NO_STREAM) return i;
    return NO_STREAM;
}

#if CONFIG_APP_DEBUG_LOGS
static bool any_log_stream(void) {
    for (int i = 0; i < REST_SSE_MAX_STREAMS; i++)
        if (s_streams[i].fd != NO_STREAM && (s_streams[i].extras & EXTRA_LOG)) return true;
    return false;
}

#endif

static void follow_log_streams(void) {
#if CONFIG_APP_DEBUG_LOGS
    debug_log_set_active(s_log_sink, any_log_stream());
#endif
}

static void drop(int slot, const char *why) {
    ESP_LOGI(TAG, "stream fd=%d %s", s_streams[slot].fd, why);
    s_streams[slot].fd = NO_STREAM;
    follow_log_streams();
}

static void broadcast(const char *data, size_t len, extras_t needs) {
    for (int i = 0; i < REST_SSE_MAX_STREAMS; i++) {
        int fd = s_streams[i].fd;
        if (fd == NO_STREAM || (s_streams[i].extras & needs) != needs) continue;
        if (httpd_socket_send(s_server, fd, data, len, 0) == (int)len) continue;
        drop(i, "dropped: send failed");
        httpd_sess_trigger_close(s_server, fd);
    }
}

static void deliver(void *arg) {
    frame_t frame = (frame_t)(uintptr_t)arg;
    char out[FRAME_MAX];
    size_t len = encode(frame, out, sizeof out);
    if (len == 0) {   // FRAME_MAX is sized for the largest frame: this is a bug, not a full buffer
        ESP_LOGE(TAG, "event %d didn't fit a frame — dropped", (int)frame);
        return;
    }
    broadcast(out, len, frame == FRAME_DEBUG ? EXTRA_DEBUG : EXTRA_NONE);
}

static void send_keepalive(void *arg) {
    (void)arg;
    broadcast(KEEPALIVE, strlen(KEEPALIVE), EXTRA_NONE);
}

static void queue(httpd_work_fn_t work, void *arg) {
    if (httpd_queue_work(s_server, work, arg) != ESP_OK) ESP_LOGW(TAG, "httpd work queue full: event lost");
}

static void on_api_event(const api_event_t *event) {
    switch (event->kind) {
    case API_EVENT_PORTS:  queue(deliver, (void *)(uintptr_t)FRAME_PORTS); break;
    case API_EVENT_POLICY: queue(deliver, (void *)(uintptr_t)FRAME_POLICY); break;
    default:               break;   // nothing on the stream carries it
    }
}

static void on_keepalive_due(void *arg) {
    (void)arg;
    queue(send_keepalive, NULL);
}

#if CONFIG_APP_DEBUG_HOOKS
static void on_debug_change(void) { queue(deliver, (void *)(uintptr_t)FRAME_DEBUG); }
#endif

#if CONFIG_APP_DEBUG_LOGS
static void deliver_log(void *arg) {
    broadcast(arg, strlen(arg), EXTRA_LOG);
    free(arg);
}

// One "event: log" with a data line per log line. CRs are dropped: SSE would read them as line breaks.
static void encode_log(const uint8_t *data, size_t len, char *out) {
    size_t n = strlen(LOG_HEAD);
    memcpy(out, LOG_HEAD, n);
    bool in_line = false;
    for (size_t i = 0; i < len; i++) {
        if (data[i] == '\r') continue;
        if (!in_line) {
            memcpy(out + n, LOG_DATA, strlen(LOG_DATA));
            n += strlen(LOG_DATA);
            in_line = true;
        }
        out[n++] = (char)data[i];
        if (data[i] == '\n') in_line = false;
    }
    if (in_line) out[n++] = '\n';
    out[n++] = '\n';
    out[n] = '\0';
}

// The drain task's sink: hand a framed copy to the httpd task. false (retried later) when out of room.
static bool on_log_chunk(const uint8_t *data, size_t len) {
    char *frame = malloc(strlen(LOG_HEAD) + len * (strlen(LOG_DATA) + 1) + sizeof FRAME_TAIL);
    if (frame == NULL) return false;
    encode_log(data, len, frame);
    if (httpd_queue_work(s_server, deliver_log, frame) == ESP_OK) return true;
    free(frame);
    return false;
}
#endif

esp_err_t rest_sse_init(httpd_handle_t server) {
    s_server = server;
    for (int i = 0; i < REST_SSE_MAX_STREAMS; i++) s_streams[i].fd = NO_STREAM;
    if (!api_subscribe(on_api_event)) return ESP_ERR_NO_MEM;
#if CONFIG_APP_DEBUG_HOOKS
    if (!debug_add_observer(on_debug_change)) return ESP_ERR_NO_MEM;
#endif
#if CONFIG_APP_DEBUG_LOGS
    ESP_RETURN_ON_ERROR(debug_log_add_sink(on_log_chunk, &s_log_sink), TAG, "log sink");
#endif
    ESP_RETURN_ON_ERROR(timer_create_named(on_keepalive_due, "rest_keepalive", &s_keepalive), TAG, "keepalive timer");
    return timer_start_periodic_ms(s_keepalive, REST_SSE_KEEPALIVE_MS);
}

// "?include=log,debug" into extras. No query or no include is none; a token this build lacks is false.
static bool parse_include(httpd_req_t *r, extras_t *extras) {
    *extras = EXTRA_NONE;
    char query[QUERY_MAX], value[QUERY_MAX];
    esp_err_t err = httpd_req_get_url_query_str(r, query, sizeof query);
    if (err == ESP_OK) err = httpd_query_key_value(query, INCLUDE_KEY, value, sizeof value);
    if (err == ESP_ERR_NOT_FOUND) return true;
    if (err != ESP_OK) return false;
    char *rest;
    for (char *t = strtok_r(value, INCLUDE_SEP, &rest); t != NULL; t = strtok_r(NULL, INCLUDE_SEP, &rest)) {
        if (LOG_EVENTS && strcmp(t, INCLUDE_LOG) == 0) *extras |= EXTRA_LOG;
        else if (DEBUG_EVENTS && strcmp(t, INCLUDE_DEBUG) == 0) *extras |= EXTRA_DEBUG;
        else return false;
    }
    return true;
}

static bool send_all(httpd_req_t *r, const char *data, size_t len) {
    return len > 0 && httpd_send(r, data, len) == (int)len;
}

static bool send_frame(httpd_req_t *r, frame_t frame) {
    char out[FRAME_MAX];
    return send_all(r, out, encode(frame, out, sizeof out));
}

esp_err_t rest_sse_open(httpd_req_t *r) {
    extras_t extras;
    if (!parse_include(r, &extras)) return ESP_ERR_INVALID_ARG;
    int slot = free_slot();
    if (slot == NO_STREAM) return ESP_ERR_NO_MEM;
    if (!send_all(r, HEADERS, strlen(HEADERS)) || !send_frame(r, FRAME_PORTS) || !send_frame(r, FRAME_POLICY)
        || ((extras & EXTRA_DEBUG) && !send_frame(r, FRAME_DEBUG))) {
        ESP_LOGW(TAG, "stream snapshot send failed fd=%d", httpd_req_to_sockfd(r));
        return ESP_FAIL;
    }
#if CONFIG_APP_DEBUG_LOGS
    if ((extras & EXTRA_LOG) && !any_log_stream()) debug_log_replay(s_log_sink);   // the first gets the backlog
#endif
    s_streams[slot] = (stream_t){ .fd = httpd_req_to_sockfd(r), .extras = extras };
    follow_log_streams();
    ESP_LOGI(TAG, "stream fd=%d open extras=%d", s_streams[slot].fd, extras);
    return ESP_OK;
}

void rest_sse_closed(int fd) {
    for (int i = 0; i < REST_SSE_MAX_STREAMS; i++)
        if (s_streams[i].fd == fd) drop(i, "closed");
}
