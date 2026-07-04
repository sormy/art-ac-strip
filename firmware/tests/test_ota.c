#include <string.h>
#include "tinytest.h"
#include "ota.h"

#include "esp_app_desc.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"

extern esp_app_desc_t g_stub_app_desc;
extern const esp_partition_t *g_stub_ota_next_part;
extern esp_err_t g_stub_ota_begin_err, g_stub_ota_write_err, g_stub_ota_end_err,
                 g_stub_ota_set_boot_err, g_stub_ota_mark_valid_err;
extern int g_stub_ota_begin_calls, g_stub_ota_write_calls, g_stub_ota_end_calls,
           g_stub_ota_set_boot_calls, g_stub_ota_abort_calls, g_stub_ota_mark_valid_calls;
extern size_t g_stub_ota_written;

static esp_partition_t s_part = { .size = 0x1D0000, .label = "ota_1" };

static void reset_world(void) {
    ota_abort();                       // clear any session left active by a prior test
    g_stub_ota_next_part   = &s_part;
    g_stub_ota_begin_err   = ESP_OK;
    g_stub_ota_write_err   = ESP_OK;
    g_stub_ota_end_err     = ESP_OK;
    g_stub_ota_set_boot_err = ESP_OK;
    g_stub_ota_mark_valid_err = ESP_OK;
    g_stub_ota_begin_calls = g_stub_ota_write_calls = g_stub_ota_end_calls = 0;
    g_stub_ota_set_boot_calls = g_stub_ota_abort_calls = g_stub_ota_mark_valid_calls = 0;
    g_stub_ota_written = 0;
    snprintf(g_stub_app_desc.version, sizeof g_stub_app_desc.version, "9.9.9");
}

static void begin_ok(uint32_t total) {
    reset_world();
    TT_ASSERT_EQ(ota_begin(total), OTA_RESULT_OK);
}

static void test_init_marks_valid_and_caches_version(void) {
    reset_world();
    TT_ASSERT_EQ(ota_init(), ESP_OK);
    TT_ASSERT_EQ(g_stub_ota_mark_valid_calls, 1);
    TT_ASSERT(strcmp(ota_version(), "9.9.9") == 0);
}

static void test_init_survives_mark_valid_error(void) {
    reset_world();
    g_stub_ota_mark_valid_err = ESP_FAIL;
    TT_ASSERT_EQ(ota_init(), ESP_OK);
}

static void test_begin_no_slot(void) {
    reset_world();
    g_stub_ota_next_part = NULL;
    TT_ASSERT_EQ(ota_begin(1000), OTA_RESULT_NO_SLOT);
}

static void test_begin_bad_size(void) {
    reset_world();
    TT_ASSERT_EQ(ota_begin(0), OTA_RESULT_BAD_SIZE);
    TT_ASSERT_EQ(ota_begin(s_part.size + 1), OTA_RESULT_BAD_SIZE);
}

static void test_begin_erases_incrementally(void) {
    begin_ok(1024);   // an upfront full-image erase blocks the host task and drops every BLE link
    TT_ASSERT_EQ(g_stub_ota_begin_size, (size_t)OTA_WITH_SEQUENTIAL_WRITES);
}

static void test_begin_flash_error(void) {
    reset_world();
    g_stub_ota_begin_err = ESP_FAIL;
    TT_ASSERT_EQ(ota_begin(1000), OTA_RESULT_FLASH);
}

static void test_begin_ok(void) {
    reset_world();
    TT_ASSERT_EQ(ota_begin(1000), OTA_RESULT_OK);
    TT_ASSERT_EQ(g_stub_ota_begin_calls, 1);
}

static void test_write_without_begin(void) {
    reset_world();
    uint8_t b[4] = {0};
    TT_ASSERT_EQ(ota_write(b, sizeof b), OTA_RESULT_STATE);
}

static void test_write_ok_accumulates(void) {
    begin_ok(100);
    uint8_t b[60] = {0};
    TT_ASSERT_EQ(ota_write(b, 60), OTA_RESULT_OK);
    TT_ASSERT_EQ(g_stub_ota_written, 60);
}

static void test_write_overflow(void) {
    begin_ok(50);
    uint8_t b[60] = {0};
    TT_ASSERT_EQ(ota_write(b, 60), OTA_RESULT_OVERFLOW);
}

static void test_write_flash_error_aborts(void) {
    begin_ok(100);
    g_stub_ota_write_err = ESP_FAIL;
    uint8_t b[10] = {0};
    TT_ASSERT_EQ(ota_write(b, 10), OTA_RESULT_FLASH);
    TT_ASSERT_EQ(g_stub_ota_abort_calls, 1);
}

static void test_end_incomplete(void) {
    begin_ok(100);
    uint8_t b[40] = {0};
    ota_write(b, 40);
    TT_ASSERT_EQ(ota_end(), OTA_RESULT_INCOMPLETE);
}

static void test_end_validate_error(void) {
    begin_ok(40);
    uint8_t b[40] = {0};
    ota_write(b, 40);
    g_stub_ota_end_err = ESP_ERR_OTA_VALIDATE_FAILED;
    TT_ASSERT_EQ(ota_end(), OTA_RESULT_VALIDATE);
}

static void test_end_set_boot_error(void) {
    begin_ok(40);
    uint8_t b[40] = {0};
    ota_write(b, 40);
    g_stub_ota_set_boot_err = ESP_FAIL;
    TT_ASSERT_EQ(ota_end(), OTA_RESULT_FLASH);
}

static void test_full_flow_stages_image(void) {
    begin_ok(100);
    uint8_t b[100] = {0};
    TT_ASSERT_EQ(ota_write(b, 100), OTA_RESULT_OK);
    TT_ASSERT_EQ(ota_end(), OTA_RESULT_OK);
    TT_ASSERT_EQ(g_stub_ota_set_boot_calls, 1);
}

static void test_abort_when_active(void) {
    begin_ok(100);
    ota_abort();
    TT_ASSERT_EQ(g_stub_ota_abort_calls, 1);
    uint8_t b[4] = {0};
    TT_ASSERT_EQ(ota_write(b, 4), OTA_RESULT_STATE);   // session cleared
}

static void test_abort_when_idle_is_noop(void) {
    reset_world();
    ota_abort();
    TT_ASSERT_EQ(g_stub_ota_abort_calls, 0);
}

TT_MAIN(
    TT_RUN(test_init_marks_valid_and_caches_version);
    TT_RUN(test_init_survives_mark_valid_error);
    TT_RUN(test_begin_no_slot);
    TT_RUN(test_begin_bad_size);
    TT_RUN(test_begin_erases_incrementally);
    TT_RUN(test_begin_flash_error);
    TT_RUN(test_begin_ok);
    TT_RUN(test_write_without_begin);
    TT_RUN(test_write_ok_accumulates);
    TT_RUN(test_write_overflow);
    TT_RUN(test_write_flash_error_aborts);
    TT_RUN(test_end_incomplete);
    TT_RUN(test_end_validate_error);
    TT_RUN(test_end_set_boot_error);
    TT_RUN(test_full_flow_stages_image);
    TT_RUN(test_abort_when_active);
    TT_RUN(test_abort_when_idle_is_noop);
)
