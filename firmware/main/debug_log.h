#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include <esp_err.h>

// Stream esp_log to transport sinks (debug builds; BLE.md `logs`, WIFI.md events). Lines are captured into
// a RAM ring continuously — even with no sink active — so boot logs survive; a drain task delivers them to
// each active sink from its own cursor. The hook never calls a sink: a transport's send path logs, and
// that would recurse.

#define DEBUG_LOG_MAX_SINKS 2   // one per transport

// Deliver one chunk of whole lines. Return false for backpressure (e.g. NimBLE mbufs exhausted): the
// drain holds that sink's cursor and retries the same bytes rather than dropping them.
typedef bool (*debug_log_sink_t)(const uint8_t *data, size_t len);

esp_err_t debug_log_init(void);   // install the capture hook + ring, no sinks; first in app_main so the backlog spans boot
esp_err_t debug_log_add_sink(debug_log_sink_t deliver, int *id);   // inactive, at the oldest byte; ESP_ERR_NO_MEM when full
void      debug_log_set_active(int id, bool active);   // inactive → the sink's cursor waits
void      debug_log_replay(int id);                    // rewind the sink's cursor to the oldest retained byte
bool      debug_log_drain_step(void);                  // one chunk to each active sink; true if any was delivered
