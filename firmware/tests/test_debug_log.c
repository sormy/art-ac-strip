#include "tinytest.h"
#include "debug_log.h"

#include <setjmp.h>
#include <stdarg.h>
#include <stdbool.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

extern vprintf_like_t g_stub_installed_hook;
extern int            g_stub_serial_calls;
extern int            g_stub_in_isr;
extern int            g_stub_task_obj;
extern TaskHandle_t   g_stub_current_task;
extern TaskFunction_t g_stub_last_task_fn;
extern void          *g_stub_last_task_arg;
extern jmp_buf        g_stub_queue_empty;

#define LINE_MAX_BYTES 180   // mirrors LOG_LINE_MAX in debug_log.c
#define QUEUE_CAP      24    // mirrors QUEUE_LEN

typedef struct { uint16_t len; uint8_t data[LINE_MAX_BYTES]; } line_t;

static uint8_t g_notify_buf[256];
static int     g_notify_len;
static int     g_notify_calls;

static void notify_cb(const uint8_t *data, size_t len) {
    g_notify_calls++;
    g_notify_len = (int)len;
    memcpy(g_notify_buf, data, len < sizeof g_notify_buf ? len : sizeof g_notify_buf);
}

static void setup(bool active) {
    g_stub_serial_calls = 0;
    g_stub_in_isr = 0;
    g_stub_current_task = 0;
    g_notify_calls = 0;
    g_notify_len = 0;
    debug_log_init(notify_cb);   // installs the hook, creates the queue, records the drain task
    debug_log_set_active(active);
}

static void emit(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    g_stub_installed_hook(fmt, ap);
    va_end(ap);
}

static void run_drain(void) {   // pop until empty — xQueueReceive longjmps out of the drain loop
    if (setjmp(g_stub_queue_empty) == 0 && g_stub_last_task_fn)
        g_stub_last_task_fn(g_stub_last_task_arg);
}

static void test_serial_always_chained(void) {
    setup(false);
    emit("hi %d", 1);
    TT_ASSERT_EQ(g_stub_serial_calls, 1);
}

static void test_inactive_does_not_enqueue(void) {
    setup(false);
    emit("nope");
    TT_ASSERT_EQ(g_stub_queue_count(), 0u);
}

static void test_active_enqueues_line(void) {
    setup(true);
    emit("hello");
    TT_ASSERT_EQ(g_stub_queue_count(), 1u);
    line_t line;
    g_stub_queue_peek(0, &line);
    TT_ASSERT_EQ(line.len, 5);
    TT_ASSERT(memcmp(line.data, "hello", 5) == 0);
}

static void test_isr_context_skips_enqueue(void) {
    setup(true);
    g_stub_in_isr = 1;
    emit("from-isr");
    TT_ASSERT_EQ(g_stub_queue_count(), 0u);
    TT_ASSERT_EQ(g_stub_serial_calls, 1);
}

static void test_drain_task_reentrancy_guard(void) {
    setup(true);
    g_stub_current_task = &g_stub_task_obj;   // pretend the emit comes from the drain task
    emit("recursed");
    TT_ASSERT_EQ(g_stub_queue_count(), 0u);   // the notify→log→re-enqueue loop is broken
}

static void test_long_line_truncates(void) {
    setup(true);
    char big[400];
    memset(big, 'a', sizeof big - 1);
    big[sizeof big - 1] = 0;
    emit("%s", big);
    line_t line;
    g_stub_queue_peek(0, &line);
    TT_ASSERT_EQ(line.len, LINE_MAX_BYTES);
}

static void test_drop_on_full(void) {
    setup(true);
    for (int i = 0; i < QUEUE_CAP + 5; i++) emit("x");
    TT_ASSERT_EQ(g_stub_queue_count(), (uint32_t)QUEUE_CAP);
}

static void test_drain_delivers_to_notify(void) {
    setup(true);
    emit("world");
    run_drain();
    TT_ASSERT_EQ(g_notify_calls, 1);
    TT_ASSERT_EQ(g_notify_len, 5);
    TT_ASSERT(memcmp(g_notify_buf, "world", 5) == 0);
}

TT_MAIN({
    TT_RUN(test_serial_always_chained);
    TT_RUN(test_inactive_does_not_enqueue);
    TT_RUN(test_active_enqueues_line);
    TT_RUN(test_isr_context_skips_enqueue);
    TT_RUN(test_drain_task_reentrancy_guard);
    TT_RUN(test_long_line_truncates);
    TT_RUN(test_drop_on_full);
    TT_RUN(test_drain_delivers_to_notify);
})
