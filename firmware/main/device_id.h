#pragma once

#include <stdint.h>

#include <esp_err.h>

#define DEVICE_ID_PREFIX "art-ac-strip-"
#define DEVICE_ID_LEN    (sizeof(DEVICE_ID_PREFIX) - 1 + 6 + 1)  // prefix + 6 hex + nul

void        device_id_format(const uint8_t mac[6], char out[DEVICE_ID_LEN]);
esp_err_t   device_id_init(void);     // reads efuse MAC, formats, caches
const char *device_id_get(void);      // valid after init returns ESP_OK
