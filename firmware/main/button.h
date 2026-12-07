#pragma once

#include <stdint.h>

#include <esp_err.h>
#include <sdkconfig.h>

#include "button_sm.h"   // button_gesture_t

typedef void (*button_gesture_cb_t)(button_gesture_t gesture);

esp_err_t button_init(void);                            // GPIO input + poll task
void      button_set_gesture_cb(button_gesture_cb_t cb);

#if CONFIG_APP_DEBUG_HOOKS
// Test backdoor: emulate the button held for ms, through the real debounce + gesture SM.
void button_inject_hold(uint32_t ms);
#endif
