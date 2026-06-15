#ifndef __ESP_CHECK_H__
#define __ESP_CHECK_H__

#include "esp_err.h"

#define ESP_RETURN_ON_ERROR(x, tag, fmt, ...)         \
    do { esp_err_t _e = (x); if (_e != ESP_OK) return _e; } while (0)

#define ESP_GOTO_ON_ERROR(x, label, tag, fmt, ...)    \
    do { esp_err_t _e = (x); if (_e != ESP_OK) goto label; } while (0)

#define ESP_ERROR_CHECK(x)  ((void)(x))

#endif
