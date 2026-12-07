#pragma once

#include <stdbool.h>
#include <stdint.h>

// Pure session bookkeeping for a streamed firmware image: tracks total/received and
// rejects out-of-order or over-long writes. The esp_ota IO lives in ota.c.

typedef enum {
    OTA_SM_IDLE = 0,
    OTA_SM_ACTIVE,
    OTA_SM_FINISHING,       // image complete, being validated and staged: still claimed until reset
} ota_sm_state_t;

typedef enum {
    OTA_SM_OK = 0,
    OTA_SM_ERR_STATE,       // write/end without an active session
    OTA_SM_ERR_SIZE,        // begin total is zero or larger than the slot
    OTA_SM_ERR_OVERFLOW,    // write would exceed the declared total
    OTA_SM_ERR_INCOMPLETE,  // end before the whole image arrived
} ota_sm_err_t;

typedef struct {
    ota_sm_state_t state;
    uint32_t total;
    uint32_t received;
} ota_sm_t;

void     ota_sm_reset(ota_sm_t *s);
bool     ota_sm_active(const ota_sm_t *s);
uint32_t ota_sm_received(const ota_sm_t *s);
uint8_t  ota_sm_progress_pct(const ota_sm_t *s);

ota_sm_err_t ota_sm_begin(ota_sm_t *s, uint32_t total, uint32_t max_size);
ota_sm_err_t ota_sm_write(ota_sm_t *s, uint32_t len);
ota_sm_err_t ota_sm_end(ota_sm_t *s);
