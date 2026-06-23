#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

// Stream esp_log over a BLE notify char (debug builds; see docs/BLE.md). Lines are captured into a RAM
// ring continuously — even with no subscriber — so boot/connect logs survive; a drain task notifies
// them and replays the whole ring when a client subscribes. The hook never calls NimBLE (the host task
// logs, and the notify path's own error logs would recurse).

// Deliver one chunk. Return false to signal backpressure (e.g. NimBLE mbufs exhausted): the drain holds
// the cursor and retries the same bytes rather than dropping them.
typedef bool (*debug_log_notify_fn)(const uint8_t *data, size_t len);

void debug_log_init(void);                  // install the capture hook + ring; call first in app_main so the backlog spans boot
void debug_log_set_sink(debug_log_notify_fn notify);   // wire the BLE notify path once it exists
void debug_log_set_active(bool active);     // false → serial + ring only, no notify draining
void debug_log_flush_backlog(void);         // rewind the drain cursor to the oldest retained byte
bool debug_log_drain_step(void);             // notify one chunk; true if one was sent (the drain task loops on this)
