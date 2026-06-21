#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Stream esp_log over a BLE notify char (debug builds; see docs/BLE.md). The hook only formats +
// enqueues; the drain task does the notify — calling NimBLE from the hook (often the host task)
// deadlocks and recurses on notify's own error logs.

typedef void (*debug_log_notify_fn)(const uint8_t *data, size_t len);

void debug_log_init(debug_log_notify_fn notify);
void debug_log_set_active(bool active);   // false → serial only, no queueing
