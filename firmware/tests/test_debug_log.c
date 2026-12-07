#include "tinytest.h"
#include "debug_log.h"

#include <stdarg.h>
#include <stdbool.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

extern vprintf_like_t g_stub_installed_hook;
extern int            g_stub_serial_calls;
extern int            g_stub_in_isr;
extern int            g_stub_task_obj;
extern TaskHandle_t   g_stub_current_task;

#define RING_SZ   256   // mirrors CONFIG_APP_DEBUG_LOGS_BUFFER_BYTES for this target
#define CHUNK_MAX 180   // mirrors CHUNK_MAX in debug_log.c

static uint8_t g_rx[1024];
static size_t  g_rx_len;
static int     g_notify_calls;
static bool    g_notify_fail;   // simulate mbuf backpressure
static int     g_sink;

static bool notify_cb(const uint8_t *data, size_t len) {
    if (g_notify_fail) return false;
    if (g_rx_len + len <= sizeof g_rx) { memcpy(g_rx + g_rx_len, data, len); g_rx_len += len; }
    g_notify_calls++;
    return true;
}

static void setup(bool active) {
    g_stub_serial_calls = 0;
    g_stub_in_isr = 0;
    g_stub_current_task = 0;
    g_rx_len = 0;
    g_notify_calls = 0;
    g_notify_fail = false;
    TT_ASSERT_EQ(debug_log_init(), ESP_OK);   // installs the hook, spawns the drain task, resets the ring
    TT_ASSERT_EQ(debug_log_add_sink(notify_cb, &g_sink), ESP_OK);
    debug_log_set_active(g_sink, active);
}

static void emit(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    g_stub_installed_hook(fmt, ap);
    va_end(ap);
}

static void emit_chars(char c, int n) {
    char buf[512];
    int k = n < (int)sizeof buf - 1 ? n : (int)sizeof buf - 1;
    memset(buf, c, k);
    buf[k] = 0;
    emit("%s", buf);
}

static void drain_all(void) {
    while (debug_log_drain_step()) {}
}

static void test_serial_always_chained(void) {
    setup(false);
    emit("hi %d", 1);
    TT_ASSERT_EQ(g_stub_serial_calls, 1);
}

static void test_captures_backlog_when_inactive(void) {
    setup(false);
    emit("boot");                       // logged before any subscriber — must still be captured
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 0u);         // nothing drained while inactive
    debug_log_set_active(g_sink, true);
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 4u);         // the backlog flushes once a subscriber attaches
    TT_ASSERT(memcmp(g_rx, "boot", 4) == 0);
}

static void test_isr_context_skips_capture(void) {
    setup(true);
    g_stub_in_isr = 1;
    emit("from-isr");
    g_stub_in_isr = 0;
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 0u);
    TT_ASSERT_EQ(g_stub_serial_calls, 1);   // serial still chained
}

static void test_drain_task_reentrancy_guard(void) {
    setup(true);
    g_stub_current_task = &g_stub_task_obj;   // pretend the emit comes from the drain task
    emit("recursed");
    g_stub_current_task = 0;
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 0u);               // the notify→log→re-capture loop is broken
}

static void test_long_line_truncates_clean(void) {
    setup(true);
    emit_chars('a', 400);
    drain_all();
    TT_ASSERT_EQ(g_rx_len, (size_t)(CHUNK_MAX - 1));   // clamped; the NUL is never emitted
    TT_ASSERT_EQ(g_rx[g_rx_len - 1], '\n');            // framing survives truncation
    TT_ASSERT(memchr(g_rx, 0, g_rx_len) == NULL);
}

static void test_chunks_end_on_line_boundaries(void) {
    setup(true);
    char line[50];
    memset(line, 'x', 49);
    line[49] = 0;
    for (int i = 0; i < 4; i++) emit("%s\n", line);   // 4 × 50 B pending > one chunk
    TT_ASSERT(debug_log_drain_step());
    TT_ASSERT_EQ(g_rx_len, 150u);                     // 3 whole lines, not a 180-byte mid-line cut
    TT_ASSERT_EQ(g_rx[149], '\n');
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 200u);
}

static void test_backlog_replay_starts_on_line_start(void) {
    setup(true);
    for (int i = 0; i < 30; i++) emit("0123456789\n");   // 330 B through the 256 B ring
    drain_all();
    g_rx_len = 0;
    debug_log_replay(g_sink);                            // rewind lands mid-line
    drain_all();
    TT_ASSERT(g_rx_len > 0);
    TT_ASSERT_EQ(g_rx_len % 11, 0u);                     // whole lines only
    TT_ASSERT_EQ(g_rx[0], '0');                          // replay opens at a line start
}

static void test_overrun_drops_oldest(void) {
    setup(true);
    emit_chars('A', 100);
    emit_chars('B', 100);
    emit_chars('C', 100);                  // 300 bytes into a 256-byte ring
    drain_all();
    TT_ASSERT_EQ(g_rx_len, (size_t)RING_SZ);   // only the newest RING_SZ bytes survive
    TT_ASSERT_EQ(g_rx[0], 'A');                // oldest 44 bytes dropped, a partial 'A' run remains
    TT_ASSERT_EQ(g_rx[RING_SZ - 1], 'C');      // newest retained
}

static void test_drain_delivers_to_notify(void) {
    setup(true);
    emit("world");
    drain_all();
    TT_ASSERT(g_notify_calls >= 1);
    TT_ASSERT_EQ(g_rx_len, 5u);
    TT_ASSERT(memcmp(g_rx, "world", 5) == 0);
}

static void test_backpressure_retries(void) {
    setup(true);
    emit("keep");
    g_notify_fail = true;
    TT_ASSERT(!debug_log_drain_step());   // notify failed → chunk not consumed
    TT_ASSERT_EQ(g_rx_len, 0u);
    g_notify_fail = false;
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 4u);           // same bytes retried, not dropped
    TT_ASSERT(memcmp(g_rx, "keep", 4) == 0);
}

static void test_replay_resends_the_ring(void) {
    setup(true);
    emit("once");
    drain_all();                  // cursor advances past "once"
    TT_ASSERT_EQ(g_rx_len, 4u);
    debug_log_replay(g_sink);     // rewind to oldest retained
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 8u);   // "once" replayed to the fresh subscriber
}

static size_t g_other_len;
static bool other_cb(const uint8_t *data, size_t len) {
    (void)data;
    g_other_len += len;
    return true;
}

static void test_sinks_keep_their_own_cursor(void) {
    setup(true);
    int other;
    TT_ASSERT_EQ(debug_log_add_sink(other_cb, &other), ESP_OK);
    g_other_len = 0;
    emit("one\n");
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 4u);
    TT_ASSERT_EQ(g_other_len, 0u);   // inactive: its cursor waits at the oldest byte
    debug_log_set_active(other, true);
    emit("two\n");
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 8u);      // the first sink got only the new line
    TT_ASSERT_EQ(g_other_len, 8u);   // the second caught up from the start
}

static void test_sink_table_full(void) {
    setup(true);
    int id;
    for (int i = 1; i < DEBUG_LOG_MAX_SINKS; i++) TT_ASSERT_EQ(debug_log_add_sink(other_cb, &id), ESP_OK);
    TT_ASSERT_EQ(debug_log_add_sink(other_cb, &id), ESP_ERR_NO_MEM);
}

TT_MAIN({
    TT_RUN(test_serial_always_chained);
    TT_RUN(test_captures_backlog_when_inactive);
    TT_RUN(test_isr_context_skips_capture);
    TT_RUN(test_drain_task_reentrancy_guard);
    TT_RUN(test_long_line_truncates_clean);
    TT_RUN(test_chunks_end_on_line_boundaries);
    TT_RUN(test_backlog_replay_starts_on_line_start);
    TT_RUN(test_overrun_drops_oldest);
    TT_RUN(test_drain_delivers_to_notify);
    TT_RUN(test_backpressure_retries);
    TT_RUN(test_replay_resends_the_ring);
    TT_RUN(test_sinks_keep_their_own_cursor);
    TT_RUN(test_sink_table_full);
})
