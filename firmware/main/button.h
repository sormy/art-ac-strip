#pragma once

#include <esp_err.h>

#include "button_sm.h"   // button_gesture_t

typedef void (*button_gesture_cb_t)(button_gesture_t gesture);

esp_err_t button_init(void);                            // GPIO input + poll task
void      button_set_gesture_cb(button_gesture_cb_t cb);
