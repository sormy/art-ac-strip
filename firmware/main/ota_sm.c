#include "ota_sm.h"

#include <string.h>

void ota_sm_reset(ota_sm_t *s) {
    memset(s, 0, sizeof *s);
}

bool ota_sm_active(const ota_sm_t *s) {
    return s->state != OTA_SM_IDLE;
}

uint32_t ota_sm_received(const ota_sm_t *s) {
    return s->received;
}

uint8_t ota_sm_progress_pct(const ota_sm_t *s) {
    if (s->total == 0) return 0;
    return (uint8_t)((uint64_t)s->received * 100u / s->total);
}

ota_sm_err_t ota_sm_begin(ota_sm_t *s, uint32_t total, uint32_t max_size) {
    if (total == 0 || total > max_size) return OTA_SM_ERR_SIZE;
    s->state = OTA_SM_ACTIVE;
    s->total = total;
    s->received = 0;
    return OTA_SM_OK;
}

ota_sm_err_t ota_sm_write(ota_sm_t *s, uint32_t len) {
    if (s->state != OTA_SM_ACTIVE) return OTA_SM_ERR_STATE;
    if (len > s->total - s->received) return OTA_SM_ERR_OVERFLOW;
    s->received += len;
    return OTA_SM_OK;
}

ota_sm_err_t ota_sm_end(ota_sm_t *s) {
    if (s->state != OTA_SM_ACTIVE) return OTA_SM_ERR_STATE;
    if (s->received != s->total) return OTA_SM_ERR_INCOMPLETE;
    s->state = OTA_SM_FINISHING;
    return OTA_SM_OK;
}
