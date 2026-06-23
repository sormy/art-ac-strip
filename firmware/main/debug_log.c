#include "debug_log.h"

#include <sdkconfig.h>

#if CONFIG_APP_BLE_LOGS

#include <stdarg.h>
#include <stdio.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#define RING_SZ    ((size_t)CONFIG_APP_BLE_LOGS_BUFFER_BYTES)
#define CHUNK_MAX  180u   // ~smallest negotiated ATT MTU payload; longer lines split across notifies

static debug_log_notify_fn s_notify;
static vprintf_like_t      s_serial;
static TaskHandle_t        s_drain;
static volatile bool       s_active;

static uint8_t      s_ring[RING_SZ];
static size_t       s_w;   // total bytes ever written (monotonic; indexes the ring mod RING_SZ)
static size_t       s_r;   // total bytes ever drained
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

static void ring_put(const uint8_t *p, size_t n) {
    if (n > RING_SZ) { p += n - RING_SZ; n = RING_SZ; }   // a line longer than the ring keeps its tail
    portENTER_CRITICAL(&s_mux);
    for (size_t i = 0; i < n; i++) s_ring[(s_w + i) % RING_SZ] = p[i];
    s_w += n;
    portEXIT_CRITICAL(&s_mux);
}

static int log_hook(const char *fmt, va_list ap) {
    int n = 0;
    if (s_serial) {
        va_list copy;
        va_copy(copy, ap);
        n = s_serial(fmt, copy);
        va_end(copy);
    }
    // Capture always (even with no subscriber) for the backlog — except from an ISR (critical section
    // unsafe there) or the drain task itself (the notify path's own logs would feed back).
    if (xPortInIsrContext() || xTaskGetCurrentTaskHandle() == s_drain) return n;
    char line[CHUNK_MAX];
    int m = vsnprintf(line, sizeof line, fmt, ap);
    if (m <= 0) return n;
    ring_put((uint8_t *)line, (size_t)m < sizeof line ? (size_t)m : sizeof line);
    return n;
}

bool debug_log_drain_step(void) {
    if (!s_active || !s_notify) return false;
    uint8_t buf[CHUNK_MAX];
    size_t r, chunk;
    portENTER_CRITICAL(&s_mux);
    if (s_w - s_r > RING_SZ) s_r = s_w - RING_SZ;   // drain fell behind: skip the overwritten bytes
    r = s_r;
    chunk = s_w - r;
    if (chunk > CHUNK_MAX) chunk = CHUNK_MAX;
    for (size_t i = 0; i < chunk; i++) buf[i] = s_ring[(r + i) % RING_SZ];
    portEXIT_CRITICAL(&s_mux);
    if (chunk == 0) return false;
    if (!s_notify(buf, chunk)) return false;        // backpressure: leave the cursor, retry these bytes
    portENTER_CRITICAL(&s_mux);
    if (s_r == r) s_r = r + chunk;                  // advance only if flush_backlog didn't rewind under us
    portEXIT_CRITICAL(&s_mux);
    return true;
}

static void drain_task(void *arg) {
    (void)arg;
    for (;;) {
        if (!debug_log_drain_step()) vTaskDelay(pdMS_TO_TICKS(20));
    }
}

void debug_log_init(void) {
    s_w = 0;
    s_r = 0;
    xTaskCreate(drain_task, "dbglog", 4096, NULL, 1, &s_drain);   // low prio; idle until a sink + subscriber exist
    s_serial = esp_log_set_vprintf(log_hook);
}

void debug_log_set_sink(debug_log_notify_fn notify) { s_notify = notify; }

void debug_log_set_active(bool active) { s_active = active; }

void debug_log_flush_backlog(void) {
    portENTER_CRITICAL(&s_mux);
    s_r = (s_w > RING_SZ) ? s_w - RING_SZ : 0;   // replay the whole retained ring to a fresh subscriber
    portEXIT_CRITICAL(&s_mux);
}

#else

void debug_log_init(void)                            {}
void debug_log_set_sink(debug_log_notify_fn notify)  { (void)notify; }
void debug_log_set_active(bool active)               { (void)active; }
void debug_log_flush_backlog(void)                   {}
bool debug_log_drain_step(void)                      { return false; }

#endif
