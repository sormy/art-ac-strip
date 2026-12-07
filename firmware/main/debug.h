#pragma once

#include <stdbool.h>

#include <esp_err.h>

// Test hooks every transport serves in debug builds (BLE `debug`, LAN /v1/debug): commands that drive
// the real code paths, and a signal when the observable state (LED pattern, pairing window) changes.

#define DEBUG_MAX_OBSERVERS 2    // one per transport
#define DEBUG_CMD_MAX       sizeof "button 60000"   // the longest command, with its nul

typedef void (*debug_observer_t)(void);

esp_err_t debug_init(void);   // after led and pairing; takes the LED observer, watches the window
bool      debug_add_observer(debug_observer_t cb);   // false when the list is full

// "button <1–60000 ms>", "reboot", or "factory" (wipe, then reboot). A restart runs half a second later,
// off the caller's task, so its reply gets out; one at a time (ESP_ERR_INVALID_STATE).
// ESP_ERR_INVALID_ARG for anything else.
esp_err_t debug_command(const char *cmd);
