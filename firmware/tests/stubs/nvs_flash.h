#ifndef _NVS_FLASH_H_
#define _NVS_FLASH_H_

#include "esp_err.h"

#define ESP_ERR_NVS_NO_FREE_PAGES      0x1100
#define ESP_ERR_NVS_NEW_VERSION_FOUND  0x1101

extern int g_stub_nvs_flash_init_err;
extern int g_stub_nvs_flash_erase_calls;

esp_err_t nvs_flash_init(void);
esp_err_t nvs_flash_erase(void);

#endif
