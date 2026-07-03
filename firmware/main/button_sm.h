#pragma once

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    BTN_NONE = 0,
    BTN_PRESS_START,     // debounced press began → clear any stale live indicator
    BTN_SHORT,           // quick tap (released before the pairing threshold)
    BTN_ARMED_PAIRING,   // crossed the pairing threshold while held → "release to pair"
    BTN_ARMED_FACTORY,   // crossed the factory threshold while held → "release to factory-reset"
    BTN_PAIRING,         // released in the pairing zone → open pairing window
    BTN_FACTORY,         // released in the factory zone → factory reset
} button_gesture_t;

typedef struct {
    bool     pressed;          // debounced level
    bool     last_raw;
    uint8_t  raw_streak;       // consecutive equal raw samples
    uint32_t press_start_ms;
    uint8_t  stage;            // armed zone reached this hold: 0 none, 1 pairing, 2 factory
} button_sm_t;

void             button_sm_reset(button_sm_t *b);

// Feed a raw level + monotonic timestamp each poll. A quick tap (< pairing hold) is a no-op.
button_gesture_t button_sm_feed(button_sm_t *b, bool raw_pressed, uint32_t now_ms);
