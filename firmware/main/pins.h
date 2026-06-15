#pragma once

// XIAO ESP32-C3 GPIO map — authoritative reference: HARDWARE.md.
// Relays avoid the strapping pins (GPIO2/8/9) and the USB-Serial-JTAG lines (GPIO18/19).

#define BOARD_RELAY_0   3   // D1
#define BOARD_RELAY_1   4   // D2
#define BOARD_RELAY_2   5   // D3
#define BOARD_RELAY_3   6   // D4
#define BOARD_RELAY_4   7   // D5
#define BOARD_RELAY_5  10   // D10
#define BOARD_BTN_USER 20   // D7, polarity via CONFIG_APP_BTN_ACTIVE_HIGH (default active-low)
#define BOARD_LED       9   // D9, strap + BOOT; polarity via CONFIG_APP_LED_ACTIVE_HIGH (default active-low)
