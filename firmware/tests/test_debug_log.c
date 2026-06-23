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

#define RING_SZ   256   // mirrors CONFIG_APP_BLE_LOGS_BUFFER_BYTES for this target
#define CHUNK_MAX 180   // mirrors CHUNK_MAX in debug_log.c

static uint8_t g_rx[1024];
static size_t  g_rx_len;
static int     g_notify_calls;
static bool    g_notify_fail;   // simulate mbuf backpressure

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
    debug_log_init();            // installs the hook, spawns the drain task, resets the ring
    debug_log_set_sink(notify_cb);
    debug_log_set_active(active);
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
    debug_log_set_active(true);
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

static void test_long_line_truncates(void) {
    setup(true);
    emit_chars('a', 400);
    drain_all();
    TT_ASSERT_EQ(g_rx_len, (size_t)CHUNK_MAX);   // the line is clamped to a chunk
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

static void test_flush_backlog_replays(void) {
    setup(true);
    emit("once");
    drain_all();                  // cursor advances past "once"
    TT_ASSERT_EQ(g_rx_len, 4u);
    debug_log_flush_backlog();    // rewind to oldest retained
    drain_all();
    TT_ASSERT_EQ(g_rx_len, 8u);   // "once" replayed to the fresh subscriber
}

TT_MAIN({
    TT_RUN(test_serial_always_chained);
    TT_RUN(test_captures_backlog_when_inactive);
    TT_RUN(test_isr_context_skips_capture);
    TT_RUN(test_drain_task_reentrancy_guard);
    TT_RUN(test_long_line_truncates);
    TT_RUN(test_overrun_drops_oldest);
    TT_RUN(test_drain_delivers_to_notify);
    TT_RUN(test_backpressure_retries);
    TT_RUN(test_flush_backlog_replays);
})
