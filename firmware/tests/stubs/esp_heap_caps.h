#ifndef _ESP_HEAP_CAPS_H_
#define _ESP_HEAP_CAPS_H_

#include <stddef.h>
#include <stdint.h>

#define MALLOC_CAP_DEFAULT (1 << 12)

size_t heap_caps_get_largest_free_block(uint32_t caps);

#endif
