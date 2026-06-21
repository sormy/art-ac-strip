#ifndef __ESP_LOG_H__
#define __ESP_LOG_H__

#include <stdarg.h>

typedef int (*vprintf_like_t)(const char *, va_list);
vprintf_like_t esp_log_set_vprintf(vprintf_like_t func);   // stub records the hook, returns a fake serial sink

extern vprintf_like_t g_stub_installed_hook;   // the hook debug_log handed to esp_log_set_vprintf
extern int            g_stub_serial_calls;     // times the chained serial sink ran

#define ESP_LOGE(tag, fmt, ...) ((void)0)
#define ESP_LOGW(tag, fmt, ...) ((void)0)
#define ESP_LOGI(tag, fmt, ...) ((void)0)
#define ESP_LOGD(tag, fmt, ...) ((void)0)
#define ESP_LOGV(tag, fmt, ...) ((void)0)

static inline const char *esp_err_to_name(int err) { (void)err; return "stub"; }

#endif
