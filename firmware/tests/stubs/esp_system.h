#ifndef _ESP_SYSTEM_H_
#define _ESP_SYSTEM_H_

extern int g_stub_esp_restart_calls;
void esp_restart(void);   // stub returns (real one is noreturn)

#endif
