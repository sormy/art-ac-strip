#ifndef INC_QUEUE_H
#define INC_QUEUE_H

#include <stdint.h>

#include "FreeRTOS.h"

typedef void *QueueHandle_t;

QueueHandle_t xQueueCreate(uint32_t len, uint32_t item_size);
BaseType_t    xQueueSend(QueueHandle_t q, const void *item, uint32_t ticks);
BaseType_t    xQueueReceive(QueueHandle_t q, void *out, uint32_t ticks);

// Test helpers: the last queue created, and a peek into its FIFO (0 = oldest).
extern QueueHandle_t g_stub_last_queue;
uint32_t g_stub_queue_count(void);
void     g_stub_queue_peek(uint32_t idx, void *out);

#endif
