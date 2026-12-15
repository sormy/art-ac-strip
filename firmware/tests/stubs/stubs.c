#include <setjmp.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "esp_err.h"
#include "esp_log.h"
#include "esp_timer.h"

#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

TaskFunction_t g_stub_last_task_fn      = 0;
void          *g_stub_last_task_arg     = 0;
int            g_stub_vtaskdelay_max    = 0;
int            g_stub_vtaskdelay_count  = 0;
jmp_buf        g_stub_task_jmpbuf;
int            g_stub_in_isr            = 0;
int            g_stub_task_obj          = 0;
TaskHandle_t   g_stub_current_task      = 0;

// --- esp_log vprintf hook: record the installed hook, hand back a counting "serial" sink ---
vprintf_like_t g_stub_installed_hook = 0;
int            g_stub_serial_calls    = 0;
static int stub_serial(const char *fmt, va_list ap) { (void)fmt; (void)ap; g_stub_serial_calls++; return 0; }
vprintf_like_t esp_log_set_vprintf(vprintf_like_t func) { g_stub_installed_hook = func; return stub_serial; }

// --- FreeRTOS queue: a fixed FIFO; receive longjmps when empty so a drain loop can be run in a test ---
typedef struct { uint32_t len, item_size, count, head; uint8_t *buf; } stub_queue_t;
QueueHandle_t g_stub_last_queue = 0;
jmp_buf       g_stub_queue_empty;

QueueHandle_t xQueueCreate(uint32_t len, uint32_t item_size) {
    stub_queue_t *q = calloc(1, sizeof *q);
    q->len = len; q->item_size = item_size; q->buf = calloc(len, item_size);
    g_stub_last_queue = q;
    return q;
}
BaseType_t xQueueSend(QueueHandle_t qh, const void *item, uint32_t ticks) {
    (void)ticks; stub_queue_t *q = qh;
    if (q->count >= q->len) return pdFALSE;
    memcpy(q->buf + ((q->head + q->count) % q->len) * q->item_size, item, q->item_size);
    q->count++;
    return pdTRUE;
}
BaseType_t xQueueReceive(QueueHandle_t qh, void *out, uint32_t ticks) {
    (void)ticks; stub_queue_t *q = qh;
    if (q->count == 0) longjmp(g_stub_queue_empty, 1);
    memcpy(out, q->buf + q->head * q->item_size, q->item_size);
    q->head = (q->head + 1) % q->len; q->count--;
    return pdTRUE;
}
uint32_t g_stub_queue_count(void) { stub_queue_t *q = g_stub_last_queue; return q ? q->count : 0; }
void g_stub_queue_peek(uint32_t idx, void *out) {
    stub_queue_t *q = g_stub_last_queue;
    memcpy(out, q->buf + ((q->head + idx) % q->len) * q->item_size, q->item_size);
}

uint64_t  g_stub_gpio_high_mask         = 0;
uint64_t  g_stub_gpio_write_mask        = 0;
esp_err_t g_stub_gpio_set_level_err     = 0;

int       g_stub_xtaskcreate_fail       = 0;

uint8_t   g_stub_mac[6]                 = {0};
esp_err_t g_stub_read_mac_err           = 0;

esp_err_t g_stub_ledc_timer_config_err   = 0;
esp_err_t g_stub_ledc_channel_config_err = 0;
esp_err_t g_stub_ledc_set_duty_err       = 0;
uint32_t  g_stub_ledc_duty[8]            = {0};

#include "esp_pm.h"
esp_err_t       g_stub_esp_pm_configure_err   = 0;
esp_pm_config_t g_stub_esp_pm_last_cfg        = {0};
int             g_stub_esp_pm_configure_calls = 0;

int g_stub_sem_create_fail = 0;

int64_t g_stub_esp_timer_us = 0;

int g_stub_esp_restart_calls = 0;
void esp_restart(void) { g_stub_esp_restart_calls++; }

#define STUB_HEAP_BYTES 100000u
uint32_t esp_get_free_heap_size(void) { return STUB_HEAP_BYTES; }
uint32_t esp_get_minimum_free_heap_size(void) { return STUB_HEAP_BYTES; }
size_t heap_caps_get_largest_free_block(uint32_t caps) { (void)caps; return STUB_HEAP_BYTES; }

// esp_timer one-shot: captures the callback so tests can fire it.
esp_timer_cb_t g_stub_esp_timer_cb          = NULL;
void          *g_stub_esp_timer_arg         = NULL;
int            g_stub_esp_timer_start_calls  = 0;
int            g_stub_esp_timer_stop_calls   = 0;

#define STUB_TIMERS_MAX 8
static esp_timer_create_args_t s_timers[STUB_TIMERS_MAX];
static int                     s_timer_count;

esp_err_t g_stub_esp_timer_create_err;
esp_err_t g_stub_esp_timer_periodic_err;
esp_err_t g_stub_esp_timer_once_err;

esp_err_t esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out) {
    if (g_stub_esp_timer_create_err) return g_stub_esp_timer_create_err;
    g_stub_esp_timer_cb  = args->callback;
    g_stub_esp_timer_arg = args->arg;
    for (int i = 0; i < s_timer_count; i++) {
        if (args->name && s_timers[i].name && strcmp(s_timers[i].name, args->name) == 0) {
            s_timers[i] = *args;   // re-created by a module re-init
            *out = (esp_timer_handle_t)1;
            return 0;
        }
    }
    if (s_timer_count < STUB_TIMERS_MAX) s_timers[s_timer_count++] = *args;
    *out = (esp_timer_handle_t)1;
    return 0;
}

bool stub_esp_timer_fire(const char *name) {
    for (int i = 0; i < s_timer_count; i++) {
        if (s_timers[i].name && strcmp(s_timers[i].name, name) == 0) {
            s_timers[i].callback(s_timers[i].arg);
            return true;
        }
    }
    return false;
}
esp_err_t esp_timer_start_once(esp_timer_handle_t h, uint64_t timeout_us) {
    (void)h; (void)timeout_us;
    g_stub_esp_timer_start_calls++;
    return g_stub_esp_timer_once_err;
}
esp_err_t esp_timer_start_periodic(esp_timer_handle_t h, uint64_t period_us) {
    (void)h; (void)period_us;
    g_stub_esp_timer_start_calls++;
    return g_stub_esp_timer_periodic_err;
}
esp_err_t esp_timer_stop(esp_timer_handle_t h) {
    (void)h;
    g_stub_esp_timer_stop_calls++;
    return 0;
}
