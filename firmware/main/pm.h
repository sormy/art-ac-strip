#pragma once

#include <esp_err.h>

// Configures dynamic frequency scaling + light sleep when CONFIG_PM_ENABLE=y.
// No-op otherwise; release-only knob in practice. Relays hold their GPIO level across
// light sleep and the button task polls through it.
esp_err_t pm_init(void);
