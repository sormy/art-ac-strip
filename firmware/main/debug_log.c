#include "debug_log.h"

#include <sdkconfig.h>

#if CONFIG_APP_BLE_LOGS

#include <stdarg.h>
#include <stdio.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

#define LOG_LINE_MAX 180u   // ~smallest negotiated ATT MTU; longer lines truncate
#define QUEUE_LEN    24u

typedef struct {
    uint16_t len;
    uint8_t  data[LOG_LINE_MAX];
} log_line_t;

static const char *TAG = "dbglog";

static debug_log_notify_fn s_notify;
static QueueHandle_t       s_queue;
static TaskHandle_t        s_drain;
static vprintf_like_t      s_serial;
static volatile bool       s_active;

static int log_hook(const char *fmt, va_list ap) {
    int n = 0;
    if (s_serial) {
        va_list copy;
        va_copy(copy, ap);
        n = s_serial(fmt, copy);
        va_end(copy);
    }
    // drain-task guard: a failed notify logs, which would re-enqueue here — feedback loop
    if (!s_active || xPortInIsrContext() || xTaskGetCurrentTaskHandle() == s_drain) return n;

    log_line_t line;
    int m = vsnprintf((char *)line.data, sizeof line.data, fmt, ap);
    if (m <= 0) return n;
    line.len = (uint16_t)((size_t)m < sizeof line.data ? (size_t)m : sizeof line.data);
    xQueueSend(s_queue, &line, 0);
    return n;
}

static void drain_task(void *arg) {
    (void)arg;
    log_line_t line;
    for (;;) {
        if (xQueueReceive(s_queue, &line, portMAX_DELAY) == pdTRUE && s_notify)
            s_notify(line.data, line.len);
    }
}

void debug_log_init(debug_log_notify_fn notify) {
    s_notify = notify;
    s_queue  = xQueueCreate(QUEUE_LEN, sizeof(log_line_t));
    if (!s_queue) { ESP_LOGE(TAG, "queue alloc failed; BLE log off"); return; }
    xTaskCreate(drain_task, "dbglog", 4096, NULL, 1, &s_drain);   // low prio
    s_serial = esp_log_set_vprintf(log_hook);
}

void debug_log_set_active(bool active) { s_active = active; }

#else

void debug_log_init(debug_log_notify_fn notify) { (void)notify; }
void debug_log_set_active(bool active)          { (void)active; }

#endif
