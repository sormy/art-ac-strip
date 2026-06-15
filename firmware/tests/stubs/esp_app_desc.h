#ifndef _ESP_APP_DESC_H_
#define _ESP_APP_DESC_H_

#include <stdint.h>

// Minimal: ota.c reads .version; config.c reads .app_elf_sha256.
typedef struct {
    char    version[32];
    char    project_name[32];
    uint8_t app_elf_sha256[32];
} esp_app_desc_t;

extern esp_app_desc_t g_stub_app_desc;

const esp_app_desc_t *esp_app_get_description(void);

#endif
