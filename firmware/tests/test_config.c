#include <string.h>
#include "tinytest.h"
#include "config.h"
#include "ports_sm.h"
#include "nvs.h"
#include "esp_app_desc.h"

extern esp_app_desc_t g_stub_app_desc;

extern int g_stub_nvs_open_err;
extern int g_stub_nvs_erase_all_calls;
extern int g_stub_nvs_flash_erase_calls;
void nvs_stub_reset(void);

#define M(v)  port_mask_from_u32((uint32_t)(v))
static uint32_t U(port_mask_t m) { return port_mask_lo32(&m); }

static void seed(const char *key, const void *val, size_t len) {
    nvs_handle_t h;
    nvs_open("acstrip", NVS_READWRITE, &h);
    nvs_set_blob(h, key, val, len);
}
static void seed_u8(const char *key, uint8_t v) {
    nvs_handle_t h;
    nvs_open("acstrip", NVS_READWRITE, &h);
    nvs_set_u8(h, key, v);
}

static void test_name_persists_and_clears(void) {
    nvs_stub_reset();
    TT_ASSERT_EQ(config_init(), ESP_OK);
    char name[CONFIG_NAME_MAX + 1];
    config_get_name(name);
    TT_ASSERT_EQ(name[0], '\0');                                    // unset until set
    TT_ASSERT_EQ(config_set_name(""), ESP_OK);                      // clearing an unset name
    TT_ASSERT_EQ(config_set_name("Desk"), ESP_OK);
    TT_ASSERT_EQ(config_init(), ESP_OK);                            // survives a reboot
    config_get_name(name);
    TT_ASSERT(strcmp(name, "Desk") == 0);
    TT_ASSERT_EQ(config_set_name("123456789012345678901234567890123"), ESP_ERR_INVALID_ARG);
    g_stub_nvs_set_str_err = ESP_FAIL;
    TT_ASSERT_EQ(config_set_name("Other"), ESP_FAIL);
    g_stub_nvs_set_str_err = 0;
    config_get_name(name);
    TT_ASSERT(strcmp(name, "Desk") == 0);                           // a failed save changes nothing
    TT_ASSERT_EQ(config_set_name(""), ESP_OK);
    TT_ASSERT_EQ(config_init(), ESP_OK);
    config_get_name(name);
    TT_ASSERT_EQ(name[0], '\0');
}

static void test_first_boot_policies_inherit_system(void) {
    nvs_stub_reset();
    TT_ASSERT_EQ(config_init(), ESP_OK);
    TT_ASSERT_EQ(U(config_get_last_state()), 0);
    TT_ASSERT_EQ(config_get_system_policy(), PORT_POLICY_OFF);   // Kconfig factory default
    port_power_on_policy_t d[PORTS_COUNT];
    config_get_policies(d);
    for (int i = 0; i < PORTS_COUNT; i++) TT_ASSERT_EQ(d[i], PORT_POLICY_INHERIT);
}

static void test_system_policy_roundtrip_and_persist(void) {
    nvs_stub_reset();
    config_init();
    TT_ASSERT_EQ(config_set_system_policy(PORT_POLICY_LAST_STATE), ESP_OK);
    TT_ASSERT_EQ(config_get_system_policy(), PORT_POLICY_LAST_STATE);
    TT_ASSERT_EQ(config_init(), ESP_OK);                          // reload from NVS
    TT_ASSERT_EQ(config_get_system_policy(), PORT_POLICY_LAST_STATE);
}

static void test_system_policy_rejects_inherit_value(void) {
    nvs_stub_reset();
    config_init();
    config_set_system_policy(PORT_POLICY_INHERIT);               // not a valid system policy
    TT_ASSERT_EQ(config_get_system_policy(), PORT_POLICY_OFF);   // clamped to off
}

static void test_init_propagates_open_error(void) {
    nvs_stub_reset();
    g_stub_nvs_open_err = ESP_FAIL;
    TT_ASSERT_EQ(config_init(), ESP_FAIL);
}

static void test_policies_roundtrip(void) {
    nvs_stub_reset();
    config_init();
    port_power_on_policy_t in[PORTS_COUNT] = {
        PORT_POLICY_ON, PORT_POLICY_OFF, PORT_POLICY_LAST_STATE,
        PORT_POLICY_OFF, PORT_POLICY_ON, PORT_POLICY_LAST_STATE };
    TT_ASSERT_EQ(config_set_policies(in), ESP_OK);
    port_power_on_policy_t out[PORTS_COUNT];
    config_get_policies(out);
    TT_ASSERT(memcmp(in, out, sizeof in) == 0);
}

static void test_last_state_roundtrip(void) {
    nvs_stub_reset();
    config_init();
    TT_ASSERT_EQ(config_set_last_state(M(0x15)), ESP_OK);
    TT_ASSERT_EQ(U(config_get_last_state()), 0x15);
    TT_ASSERT_EQ(config_set_last_state(M(0x3F)), ESP_OK);   // all 6 outlets
    TT_ASSERT_EQ(U(config_get_last_state()), 0x3F);
}

static void test_values_persist_across_reinit(void) {
    nvs_stub_reset();
    config_init();
    port_power_on_policy_t in[PORTS_COUNT] = {
        PORT_POLICY_LAST_STATE, PORT_POLICY_ON, PORT_POLICY_OFF,
        PORT_POLICY_OFF, PORT_POLICY_OFF, PORT_POLICY_ON };
    config_set_policies(in);
    config_set_last_state(M(0x0A));

    TT_ASSERT_EQ(config_init(), ESP_OK);   // re-open with schema present
    port_power_on_policy_t out[PORTS_COUNT];
    config_get_policies(out);
    TT_ASSERT(memcmp(in, out, sizeof in) == 0);
    TT_ASSERT_EQ(U(config_get_last_state()), 0x0A);
}

static void test_corrupt_policy_byte_loads_off(void) {
    nvs_stub_reset();
    seed_u8("schema", 4);                            // current SCHEMA_VERSION
    uint8_t bad[PORTS_COUNT] = {5, 1, 0, 0, 0, 0};   // byte 0 invalid (> INHERIT)
    seed("policies", bad, sizeof bad);
    TT_ASSERT_EQ(config_init(), ESP_OK);
    port_power_on_policy_t d[PORTS_COUNT];
    config_get_policies(d);
    TT_ASSERT_EQ(d[0], PORT_POLICY_OFF);
    TT_ASSERT_EQ(d[1], PORT_POLICY_ON);
}

static void test_schema_mismatch_resets(void) {
    nvs_stub_reset();
    seed_u8("schema", 99);
    seed_u8("laststate", 0x3F);
    TT_ASSERT_EQ(config_init(), ESP_OK);
    TT_ASSERT(g_stub_nvs_erase_all_calls >= 1);
    TT_ASSERT_EQ(U(config_get_last_state()), 0);
}

static void test_factory_reset_erases_flash(void) {
    nvs_stub_reset();
    config_init();
    config_set_last_state(M(0x1F));
    TT_ASSERT_EQ(config_factory_reset(), ESP_OK);
    TT_ASSERT_EQ(g_stub_nvs_flash_erase_calls, 1);
}

static void test_firmware_changed_tracks_build_id(void) {
    nvs_stub_reset();
    memset(g_stub_app_desc.app_elf_sha256, 0xAB, sizeof g_stub_app_desc.app_elf_sha256);
    config_init();
    TT_ASSERT(config_firmware_changed());          // first sight of this build
    TT_ASSERT(!config_firmware_changed());          // same build → no change
    TT_ASSERT_EQ(config_init(), ESP_OK);            // reload; id persisted
    TT_ASSERT(!config_firmware_changed());
    memset(g_stub_app_desc.app_elf_sha256, 0xCD, sizeof g_stub_app_desc.app_elf_sha256);
    TT_ASSERT(config_firmware_changed());           // new build id → change again
}

TT_MAIN(
    TT_RUN(test_name_persists_and_clears);
    TT_RUN(test_first_boot_policies_inherit_system);
    TT_RUN(test_system_policy_roundtrip_and_persist);
    TT_RUN(test_system_policy_rejects_inherit_value);
    TT_RUN(test_init_propagates_open_error);
    TT_RUN(test_policies_roundtrip);
    TT_RUN(test_last_state_roundtrip);
    TT_RUN(test_values_persist_across_reinit);
    TT_RUN(test_corrupt_policy_byte_loads_off);
    TT_RUN(test_schema_mismatch_resets);
    TT_RUN(test_factory_reset_erases_flash);
    TT_RUN(test_firmware_changed_tracks_build_id);
)
