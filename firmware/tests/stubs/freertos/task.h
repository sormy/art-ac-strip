#ifndef INC_TASK_H
#define INC_TASK_H

#include <setjmp.h>
#include <stdint.h>

#include "FreeRTOS.h"

typedef void (*TaskFunction_t)(void *);
typedef int  BaseType_t;
typedef int *TaskHandle_t;

extern int            g_stub_xtaskcreate_fail;
extern TaskFunction_t g_stub_last_task_fn;
extern void          *g_stub_last_task_arg;
extern int            g_stub_vtaskdelay_max;     // 0 = no longjmp; >0 = jump out after N delays
extern int            g_stub_vtaskdelay_count;
extern jmp_buf        g_stub_task_jmpbuf;

static inline BaseType_t xTaskCreate(TaskFunction_t fn, const char *name,
                                      uint32_t stack, void *arg,
                                      unsigned prio, TaskHandle_t *out) {
    (void)name; (void)stack; (void)prio; (void)out;
    if (g_stub_xtaskcreate_fail) return pdFAIL;
    g_stub_last_task_fn  = fn;
    g_stub_last_task_arg = arg;
    return pdPASS;
}

static inline void vTaskDelay(uint32_t ticks) {
    (void)ticks;
    if (g_stub_vtaskdelay_max > 0 &&
        ++g_stub_vtaskdelay_count >= g_stub_vtaskdelay_max) {
        longjmp(g_stub_task_jmpbuf, 1);
    }
}

// Run the last-registered task for N vTaskDelay iterations, then return.
static inline void stub_run_last_task_iterations(int n) {
    g_stub_vtaskdelay_count = 0;
    g_stub_vtaskdelay_max   = n;
    if (setjmp(g_stub_task_jmpbuf) == 0 && g_stub_last_task_fn) {
        g_stub_last_task_fn(g_stub_last_task_arg);
    }
    g_stub_vtaskdelay_max = 0;
}

#endif
