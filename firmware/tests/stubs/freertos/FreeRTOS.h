#ifndef INC_FREERTOS_H
#define INC_FREERTOS_H

#include <stddef.h>
#include <stdint.h>

#define pdPASS  1
#define pdFAIL  0
#define pdTRUE  1
#define pdFALSE 0

#define pdMS_TO_TICKS(ms)  ((uint32_t)(ms))
#define portMAX_DELAY      0xffffffffUL

typedef int BaseType_t;

typedef int portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED 0
#define portENTER_CRITICAL(mux) ((void)(mux))
#define portEXIT_CRITICAL(mux)  ((void)(mux))

extern int g_stub_in_isr;
static inline BaseType_t xPortInIsrContext(void) { return g_stub_in_isr; }

#endif
