#ifndef _ESP_PARTITION_H_
#define _ESP_PARTITION_H_

#include <stdint.h>

// Minimal: ota.c only reads .size and .label.
typedef struct {
    uint32_t size;
    char     label[17];
} esp_partition_t;

#endif
