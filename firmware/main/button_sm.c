#include "button_sm.h"

#include <string.h>

#include <sdkconfig.h>

#define DEBOUNCE_SAMPLES  2u
#define PAIRING_HOLD_MS   CONFIG_APP_BTN_PAIRING_HOLD_MS
#define FACTORY_HOLD_MS   CONFIG_APP_BTN_FACTORY_HOLD_MS

_Static_assert(PAIRING_HOLD_MS < FACTORY_HOLD_MS, "pairing hold must be shorter than factory");

void button_sm_reset(button_sm_t *b) {
    memset(b, 0, sizeof *b);
}

button_gesture_t button_sm_feed(button_sm_t *b, bool raw_pressed, uint32_t now_ms) {
    if (raw_pressed == b->last_raw) {
        if (b->raw_streak < DEBOUNCE_SAMPLES) b->raw_streak++;
    } else {
        b->last_raw = raw_pressed;
        b->raw_streak = 1;
    }
    bool debounced = (b->raw_streak >= DEBOUNCE_SAMPLES) ? b->last_raw : b->pressed;

    if (debounced && !b->pressed) {
        b->pressed = true;
        b->press_start_ms = now_ms;
        b->stage = 0;
        return BTN_PRESS_START;
    }
    if (!debounced && b->pressed) {
        b->pressed = false;
        uint32_t held = now_ms - b->press_start_ms;   // release executes the zone reached
        if (held >= FACTORY_HOLD_MS) return BTN_FACTORY;
        if (held >= PAIRING_HOLD_MS) return BTN_PAIRING;
        return BTN_SHORT;
    }
    if (debounced) {                                  // arm zones live, while still held
        uint32_t held = now_ms - b->press_start_ms;
        if (b->stage < 2 && held >= FACTORY_HOLD_MS) { b->stage = 2; return BTN_ARMED_FACTORY; }
        if (b->stage < 1 && held >= PAIRING_HOLD_MS) { b->stage = 1; return BTN_ARMED_PAIRING; }
    }
    return BTN_NONE;
}
