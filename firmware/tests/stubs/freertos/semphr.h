#ifndef SEMAPHORE_H
#define SEMAPHORE_H

#include <stdint.h>

#include "FreeRTOS.h"

typedef void *SemaphoreHandle_t;

extern int g_stub_sem_create_fail;

static inline SemaphoreHandle_t xSemaphoreCreateMutex(void) {
    return g_stub_sem_create_fail ? (SemaphoreHandle_t)0 : (SemaphoreHandle_t)1;
}
static inline int xSemaphoreTake(SemaphoreHandle_t s, uint32_t t) { (void)s; (void)t; return pdPASS; }
static inline int xSemaphoreGive(SemaphoreHandle_t s)             { (void)s;          return pdPASS; }

#define portMAX_DELAY 0xFFFFFFFFu

#endif
