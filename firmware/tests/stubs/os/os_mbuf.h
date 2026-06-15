#ifndef _OS_OS_MBUF_H_
#define _OS_OS_MBUF_H_

#include <stddef.h>
#include <stdint.h>

#define STUB_MBUF_CAP 256

struct os_mbuf {
    uint8_t  data[STUB_MBUF_CAP];
    uint16_t len;
};

extern int g_stub_mbuf_alloc_fail;     // when set, ble_hs_mbuf_from_flat returns NULL

static inline int os_mbuf_append(struct os_mbuf *om, const void *data, uint16_t len) {
    if (!om || om->len + len > STUB_MBUF_CAP) return -1;
    for (uint16_t i = 0; i < len; i++) om->data[om->len + i] = ((const uint8_t *)data)[i];
    om->len += len;
    return 0;
}

#endif
