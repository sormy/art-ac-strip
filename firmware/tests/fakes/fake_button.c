#include "button.h"

// The debug hook's button injection, recorded instead of driving the gesture SM.
int      g_fake_button_inject_calls;
uint32_t g_fake_button_inject_ms;

void button_inject_hold(uint32_t ms) {
    g_fake_button_inject_calls++;
    g_fake_button_inject_ms = ms;
}
