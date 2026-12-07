#pragma once

#include <stddef.h>
#include <stdint.h>

#include <esp_err.h>

// BLE OTA control-characteristic opcodes (see BLE.md).
#define OTA_OP_BEGIN   0x01   // + total_size (u32 LE)
#define OTA_OP_END     0x02
#define OTA_OP_ABORT   0x03
#define OTA_OP_REBOOT  0x04

typedef enum {
    OTA_RESULT_OK = 0,
    OTA_RESULT_NO_SLOT,      // no inactive OTA partition
    OTA_RESULT_BAD_SIZE,     // image too big for the slot / zero
    OTA_RESULT_STATE,        // write/end without an active session
    OTA_RESULT_OVERFLOW,     // more data than declared
    OTA_RESULT_INCOMPLETE,   // end before the whole image arrived
    OTA_RESULT_VALIDATE,     // esp_ota_end rejected the image
    OTA_RESULT_FLASH,        // esp_ota IO error
    OTA_RESULT_BUSY,         // another owner's session is open
} ota_result_t;

esp_err_t   ota_init(void);          // confirm a pending image, cache the running version
const char *ota_version(void);       // running firmware version string

// Each transport passes its own token as owner. Its own re-begin restarts the session (a flasher
// retrying); another owner's calls get BUSY (abort: nothing) until that session ends.
ota_result_t ota_begin(const void *owner, uint32_t total_size);
ota_result_t ota_write(const void *owner, const uint8_t *data, size_t len);
ota_result_t ota_end(const void *owner);     // validate + stage; caller reboots to apply
void         ota_abort(const void *owner);
