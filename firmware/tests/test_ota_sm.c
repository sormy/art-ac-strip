#include "tinytest.h"
#include "ota_sm.h"

#define MAX_SIZE 0x1D0000u

static void test_begin_activates(void) {
    ota_sm_t s; ota_sm_reset(&s);
    TT_ASSERT_EQ(ota_sm_begin(&s, 1000, MAX_SIZE), OTA_SM_OK);
    TT_ASSERT(ota_sm_active(&s));
    TT_ASSERT_EQ(ota_sm_received(&s), 0);
}

static void test_begin_rejects_zero_and_oversize(void) {
    ota_sm_t s; ota_sm_reset(&s);
    TT_ASSERT_EQ(ota_sm_begin(&s, 0, MAX_SIZE), OTA_SM_ERR_SIZE);
    TT_ASSERT_EQ(ota_sm_begin(&s, MAX_SIZE + 1, MAX_SIZE), OTA_SM_ERR_SIZE);
    TT_ASSERT(!ota_sm_active(&s));
}

static void test_write_advances_and_progress(void) {
    ota_sm_t s; ota_sm_reset(&s);
    ota_sm_begin(&s, 200, MAX_SIZE);
    TT_ASSERT_EQ(ota_sm_write(&s, 50), OTA_SM_OK);
    TT_ASSERT_EQ(ota_sm_received(&s), 50);
    TT_ASSERT_EQ(ota_sm_progress_pct(&s), 25);
}

static void test_write_without_session_rejected(void) {
    ota_sm_t s; ota_sm_reset(&s);
    TT_ASSERT_EQ(ota_sm_write(&s, 10), OTA_SM_ERR_STATE);
}

static void test_write_overflow_rejected(void) {
    ota_sm_t s; ota_sm_reset(&s);
    ota_sm_begin(&s, 100, MAX_SIZE);
    ota_sm_write(&s, 100);
    TT_ASSERT_EQ(ota_sm_write(&s, 1), OTA_SM_ERR_OVERFLOW);
}

static void test_exact_fit_accepted(void) {
    ota_sm_t s; ota_sm_reset(&s);
    ota_sm_begin(&s, 100, MAX_SIZE);
    TT_ASSERT_EQ(ota_sm_write(&s, 60), OTA_SM_OK);
    TT_ASSERT_EQ(ota_sm_write(&s, 40), OTA_SM_OK);
}

static void test_end_requires_full_image(void) {
    ota_sm_t s; ota_sm_reset(&s);
    ota_sm_begin(&s, 100, MAX_SIZE);
    ota_sm_write(&s, 99);
    TT_ASSERT_EQ(ota_sm_end(&s), OTA_SM_ERR_INCOMPLETE);
    ota_sm_write(&s, 1);
    TT_ASSERT_EQ(ota_sm_end(&s), OTA_SM_OK);
    TT_ASSERT(ota_sm_active(&s));                       // claimed until the caller resets it
    TT_ASSERT_EQ(ota_sm_write(&s, 1), OTA_SM_ERR_STATE);
    TT_ASSERT_EQ(ota_sm_end(&s), OTA_SM_ERR_STATE);
    ota_sm_reset(&s);
    TT_ASSERT(!ota_sm_active(&s));
}

static void test_end_without_session_rejected(void) {
    ota_sm_t s; ota_sm_reset(&s);
    TT_ASSERT_EQ(ota_sm_end(&s), OTA_SM_ERR_STATE);
}

static void test_begin_restarts_session(void) {
    ota_sm_t s; ota_sm_reset(&s);
    ota_sm_begin(&s, 100, MAX_SIZE);
    ota_sm_write(&s, 80);
    TT_ASSERT_EQ(ota_sm_begin(&s, 50, MAX_SIZE), OTA_SM_OK);   // restart
    TT_ASSERT_EQ(ota_sm_received(&s), 0);
}

static void test_progress_zero_total(void) {
    ota_sm_t s; ota_sm_reset(&s);
    TT_ASSERT_EQ(ota_sm_progress_pct(&s), 0);
}

TT_MAIN(
    TT_RUN(test_begin_activates);
    TT_RUN(test_begin_rejects_zero_and_oversize);
    TT_RUN(test_write_advances_and_progress);
    TT_RUN(test_write_without_session_rejected);
    TT_RUN(test_write_overflow_rejected);
    TT_RUN(test_exact_fit_accepted);
    TT_RUN(test_end_requires_full_image);
    TT_RUN(test_end_without_session_rejected);
    TT_RUN(test_begin_restarts_session);
    TT_RUN(test_progress_zero_total);
)
