#include "debug_log.h"

#include <sdkconfig.h>

#if CONFIG_APP_DEBUG_LOGS

#include <stdarg.h>
#include <stdio.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#define RING_SZ    ((size_t)CONFIG_APP_DEBUG_LOGS_BUFFER_BYTES)
#define DRAIN_IDLE_MS  20
#define DRAIN_STACK    4096
#define DRAIN_PRIORITY 1   // low; idle until a sink is active
#define CHUNK_MAX  180u   // ~smallest negotiated ATT MTU payload; longer lines split across deliveries

typedef struct {
    debug_log_sink_t deliver;
    volatile bool    active;
    size_t           r;        // total bytes this sink has consumed (monotonic, like s_w)
    bool             resync;   // cursor was force-moved (overrun / replay) and may sit mid-line
} sink_t;

static vprintf_like_t s_serial;
static TaskHandle_t   s_drain;
static sink_t         s_sinks[DEBUG_LOG_MAX_SINKS];
static int            s_sink_count;

static uint8_t      s_ring[RING_SZ];
static size_t       s_w;   // total bytes ever written (monotonic; indexes the ring mod RING_SZ)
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
    // Capture always (even with no sink active) for the backlog — except from an ISR (critical section
    // unsafe there) or the drain task itself (a sink's own logs would feed back).
    if (xPortInIsrContext() || xTaskGetCurrentTaskHandle() == s_drain) return n;
    char line[CHUNK_MAX];
    int m = vsnprintf(line, sizeof line, fmt, ap);
    if (m <= 0) return n;
    size_t len = (size_t)m;
    if (len >= sizeof line) {   // truncated: vsnprintf NUL-terminated and the newline fell off
        len = sizeof line - 1;
        line[len - 1] = '\n';   // keep the stream line-framed; never emit the NUL
    }
    ring_put((uint8_t *)line, len);
    return n;
}

static bool drain_sink(sink_t *sink) {
    uint8_t buf[CHUNK_MAX];
    size_t r, chunk;
    bool resync;
    portENTER_CRITICAL(&s_mux);
    if (s_w - sink->r > RING_SZ) { sink->r = s_w - RING_SZ; sink->resync = true; }   // fell behind: landed mid-line
    r = sink->r;
    resync = sink->resync;
    sink->resync = false;   // best-effort: one skip attempt per force-move
    chunk = s_w - r;
    if (chunk > CHUNK_MAX) chunk = CHUNK_MAX;
    for (size_t i = 0; i < chunk; i++) buf[i] = s_ring[(r + i) % RING_SZ];
    portEXIT_CRITICAL(&s_mux);
    if (chunk == 0) return false;

    size_t start = 0;
    if (resync) {   // drop the partial line the forced cursor landed in; if no newline, forward as-is
        while (start < chunk && buf[start] != '\n') start++;
        start = (start < chunk) ? start + 1 : 0;
    }
    size_t end = chunk;
    if (chunk == CHUNK_MAX) {   // a full window likely splits a line: cut at the last newline
        while (end > start && buf[end - 1] != '\n') end--;
        if (end == start) end = chunk;   // one over-long unbroken run → forward as-is
    }
    if (end > start && !sink->deliver(buf + start, end - start)) {   // backpressure: retry the same bytes
        if (resync) { portENTER_CRITICAL(&s_mux); sink->resync = true; portEXIT_CRITICAL(&s_mux); }
        return false;
    }
    portENTER_CRITICAL(&s_mux);
    if (sink->r == r) sink->r = r + end;   // consumed the skipped prefix + the sent lines
    portEXIT_CRITICAL(&s_mux);
    return true;
}

bool debug_log_drain_step(void) {
    bool delivered = false;
    for (int i = 0; i < s_sink_count; i++)
        if (s_sinks[i].active && drain_sink(&s_sinks[i])) delivered = true;
    return delivered;
}

static void drain_task(void *arg) {
    (void)arg;
    for (;;) {
        if (!debug_log_drain_step()) vTaskDelay(pdMS_TO_TICKS(DRAIN_IDLE_MS));
    }
}

esp_err_t debug_log_init(void) {
    s_w = 0;
    s_sink_count = 0;
    if (xTaskCreate(drain_task, "dbglog", DRAIN_STACK, NULL, DRAIN_PRIORITY, &s_drain) != pdPASS) return ESP_ERR_NO_MEM;
    s_serial = esp_log_set_vprintf(log_hook);
    return ESP_OK;
}

esp_err_t debug_log_add_sink(debug_log_sink_t deliver, int *id) {
    if (s_sink_count == DEBUG_LOG_MAX_SINKS) return ESP_ERR_NO_MEM;
    s_sinks[s_sink_count] = (sink_t){ .deliver = deliver };
    *id = s_sink_count++;
    return ESP_OK;
}

void debug_log_set_active(int id, bool active) { s_sinks[id].active = active; }

void debug_log_replay(int id) {
    portENTER_CRITICAL(&s_mux);
    if (s_w > RING_SZ) {   // replay the whole retained ring; the rewind lands mid-line → resync
        s_sinks[id].r = s_w - RING_SZ;
        s_sinks[id].resync = true;
    } else {
        s_sinks[id].r = 0;
    }
    portEXIT_CRITICAL(&s_mux);
}

#endif
