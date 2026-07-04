#include "relay.h"

#include <driver/gpio.h>
#include <esp_check.h>
#include <esp_log.h>
#include <sdkconfig.h>

#include "pins.h"

#if CONFIG_APP_RELAY_ACTIVE_HIGH
#define LEVEL_ON   1u
#define LEVEL_OFF  0u
#else
#define LEVEL_ON   0u
#define LEVEL_OFF  1u
#endif

static const char *TAG = "relay";

// Board pin list; the first RELAY_COUNT (== PORTS_COUNT) are wired. Extend per board to raise N.
static const int RELAY_GPIO[] = {
    BOARD_RELAY_0, BOARD_RELAY_1, BOARD_RELAY_2,
    BOARD_RELAY_3, BOARD_RELAY_4, BOARD_RELAY_5,
};
_Static_assert(RELAY_COUNT <= sizeof RELAY_GPIO / sizeof RELAY_GPIO[0],
               "PORTS_COUNT exceeds the board's relay pin map (pins.h)");

esp_err_t relay_set(uint8_t port, bool on) {
    if (port >= RELAY_COUNT) return ESP_ERR_INVALID_ARG;
    return gpio_set_level(RELAY_GPIO[port], on ? LEVEL_ON : LEVEL_OFF);
}

esp_err_t relay_set_mask(port_mask_t mask) {
    for (uint8_t i = 0; i < RELAY_COUNT; i++) {
        ESP_RETURN_ON_ERROR(relay_set(i, port_mask_get(&mask, i)), TAG, "set port %u", i);
    }
    return ESP_OK;
}

esp_err_t relay_init(void) {
    uint64_t pins = 0;
    for (uint8_t i = 0; i < RELAY_COUNT; i++) pins |= (1ULL << RELAY_GPIO[i]);
    gpio_config_t cfg = {
        .pin_bit_mask = pins,
        .mode         = GPIO_MODE_OUTPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    ESP_RETURN_ON_ERROR(gpio_config(&cfg), TAG, "gpio_config");
    ESP_RETURN_ON_ERROR(relay_set_mask(port_mask_zero()), TAG, "all off");   // OFF before any state is applied
    ESP_LOGI(TAG, "init %u relays (active %s)", RELAY_COUNT, LEVEL_ON ? "high" : "low");
    return ESP_OK;
}
