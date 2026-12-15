#ifndef _ESP_SYSTEM_H_
#define _ESP_SYSTEM_H_

extern int g_stub_esp_restart_calls;
void esp_restart(void);   // stub returns (real one is noreturn)

#include <stdint.h>
uint32_t esp_get_free_heap_size(void);
uint32_t esp_get_minimum_free_heap_size(void);

#endif
