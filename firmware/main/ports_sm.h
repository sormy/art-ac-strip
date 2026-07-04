#pragma once

#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include <sdkconfig.h>

#define PORTS_COUNT      ((uint8_t)CONFIG_APP_PORTS_COUNT)      // 1..255, board-specific (Kconfig)
#define PORTS_MASK_BYTES (((unsigned)PORTS_COUNT + 7u) / 8u)    // ceil(N/8): port bitmask width

_Static_assert(PORTS_COUNT >= 1 && PORTS_COUNT <= 255,
               "CONFIG_APP_PORTS_COUNT must be 1..255 (port_count is a u8 on the wire)");

// Port on/off bitmask, little-endian: bit n = port n ON, at byte n/8, bit n%8. Sized to N (`ceil(N/8)`
// bytes), so it is also the on-wire status/mask layout — encode/decode are a memcpy.
typedef struct { uint8_t b[PORTS_MASK_BYTES]; } port_mask_t;

static inline bool port_mask_get(const port_mask_t *m, uint8_t port) {
    return (m->b[port >> 3] >> (port & 7u)) & 1u;
}

static inline void port_mask_put(port_mask_t *m, uint8_t port, bool on) {
    uint8_t bit = (uint8_t)(1u << (port & 7u));
    if (on) m->b[port >> 3] |= bit;
    else    m->b[port >> 3] = (uint8_t)(m->b[port >> 3] & ~bit);
}

static inline bool port_mask_eq(const port_mask_t *a, const port_mask_t *b) {
    return memcmp(a->b, b->b, PORTS_MASK_BYTES) == 0;
}

// Low 32 outlets as a scalar — for logging only (shows the full mask for the usual ≤32-port strip).
static inline uint32_t port_mask_lo32(const port_mask_t *m) {
    uint32_t v = 0;
    for (unsigned i = 0; i < PORTS_MASK_BYTES && i < 4u; i++) v |= (uint32_t)m->b[i] << (8u * i);
    return v;
}

static inline port_mask_t port_mask_from_u32(uint32_t v) {
    port_mask_t m;
    memset(m.b, 0, PORTS_MASK_BYTES);
    for (unsigned i = 0; i < PORTS_MASK_BYTES && i < 4u; i++) m.b[i] = (uint8_t)(v >> (8u * i));
    return m;
}

// True if a decoded mask sets only real ports — the padding bits above N (last byte only) must be 0.
static inline bool port_mask_within_n(const port_mask_t *m) {
    unsigned rem = PORTS_COUNT & 7u;   // real bits in the top byte; 0 = the byte is fully used
    return !rem || !(m->b[PORTS_MASK_BYTES - 1] & (uint8_t)(0xFFu << rem));
}

static inline port_mask_t port_mask_zero(void) {
    port_mask_t m;
    memset(m.b, 0, PORTS_MASK_BYTES);
    return m;
}

static inline port_mask_t port_mask_full(void) {
    port_mask_t m = port_mask_zero();
    for (uint8_t i = 0; i < PORTS_COUNT; i++) port_mask_put(&m, i, true);
    return m;
}

typedef enum {
    PORT_POLICY_OFF        = 0,
    PORT_POLICY_ON         = 1,
    PORT_POLICY_LAST_STATE = 2,
    PORT_POLICY_INHERIT    = 3,   // follow the system policy (off/on/last)
} port_power_on_policy_t;

typedef enum {
    PORTS_SM_OK = 0,
    PORTS_SM_ERR_PORT_RANGE,   // port index or mask bit outside 0..PORTS_COUNT-1
    PORTS_SM_ERR_BAD_POLICY,   // port_power_on_policy_t value out of range
    PORTS_SM_ERR_HARDWARE,     // relay GPIO write failed; ports.c rolled the SM back
} ports_sm_err_t;

typedef struct {
    port_mask_t mask;   // bit n = port n ON
} ports_sm_t;

void        ports_sm_reset(ports_sm_t *s);
port_mask_t ports_sm_mask(const ports_sm_t *s);

// Pure restore: OFF→0, ON→1, LAST_STATE→bit from last_state, INHERIT→follow
// system_policy (itself off/on/last). Invalid policy → OFF.
port_mask_t ports_sm_resolve_startup(const port_power_on_policy_t behavior[PORTS_COUNT],
                                     port_mask_t last_state, port_power_on_policy_t system_policy);

// True if any port effectively resolves to LAST_STATE (INHERIT ports follow system_policy). When false,
// last-state is never read at startup, so it needn't be persisted.
bool ports_sm_any_last_state(const port_power_on_policy_t behavior[PORTS_COUNT],
                             port_power_on_policy_t system_policy);

ports_sm_err_t ports_sm_set_port(ports_sm_t *s, uint8_t port, bool on);
ports_sm_err_t ports_sm_toggle  (ports_sm_t *s, uint8_t port);
ports_sm_err_t ports_sm_set_mask(ports_sm_t *s, port_mask_t mask);   // reject bits >= PORTS_COUNT
void           ports_sm_all_on  (ports_sm_t *s);
void           ports_sm_all_off (ports_sm_t *s);
