#pragma once

#include <stdbool.h>
#include <stdint.h>

#include <esp_err.h>

#include "ports_sm.h"   // PORTS_COUNT

#define RELAY_COUNT PORTS_COUNT

esp_err_t relay_init(void);                    // config all relay GPIOs as outputs, drive OFF
esp_err_t relay_set(uint8_t port, bool on);    // port < RELAY_COUNT
esp_err_t relay_set_mask(port_mask_t mask);    // apply all relays at once (bit n = port n ON)
