#include "ble.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <esp_check.h>
#include <esp_log.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>
#include <host/ble_gap.h>
#include <host/ble_gatt.h>
#include <host/ble_hs.h>
#include <host/ble_hs_pvcy.h>
#include <host/util/util.h>
#include <host/ble_store.h>
#include <nimble/nimble_npl.h>
#include <nimble/nimble_port.h>
#include <nimble/nimble_port_freertos.h>
#include <sdkconfig.h>
#include <services/gap/ble_svc_gap.h>
#include <services/gatt/ble_svc_gatt.h>

// The config bond store has no public header in IDF; declare it like the NimBLE examples.
extern void ble_store_config_init(void);

#include "api.h"
#include "auth.h"
#include "ble_proto.h"
#include "bytes.h"
#include "debug.h"
#include "debug_log.h"
#include "device_id.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "timer_util.h"
#if CONFIG_APP_BLE_WIFI_SETUP
#include "wifi.h"
#endif

#define ADV_INTERVAL_MS       100
#define CONN_INT_MIN_MS       30
#define CONN_INT_MAX_MS       50
#define SUPERVISION_TO_MS     4000
#define ADV_UNIT_US           625
#define CONN_INT_UNIT_US      1250
#define SUPERVISION_UNIT_MS   10

#define CONN_INT_MIN_UNITS    ((CONN_INT_MIN_MS * US_PER_MS) / CONN_INT_UNIT_US)
#define CONN_INT_MAX_UNITS    ((CONN_INT_MAX_MS * US_PER_MS) / CONN_INT_UNIT_US)
#define ADV_INTERVAL_UNITS    ((ADV_INTERVAL_MS * US_PER_MS) / ADV_UNIT_US)
#define SUPERVISION_UNITS     (SUPERVISION_TO_MS / SUPERVISION_UNIT_MS)

#define MAX_CLIENTS           CONFIG_BT_NIMBLE_MAX_CONNECTIONS

#if CONFIG_APP_BLE_AUTH_BONDED
#define CTRL_READ   (BLE_GATT_CHR_F_READ  | BLE_GATT_CHR_F_READ_ENC)
#define CTRL_WRITE  (BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_ENC)
#else
#define CTRL_READ   BLE_GATT_CHR_F_READ
#define CTRL_WRITE  BLE_GATT_CHR_F_WRITE
#endif

static const char *TAG = "ble";

// Base d05e0000-d055-4d05-e000-d055e6d055e6; slot byte distinguishes svc/char.
#define UUID_BYTES(slot_lo, slot_hi) \
    0xe6,0x55,0xd0,0xe6,0x55,0xd0,0x00,0xe0,0x05,0x4d,0x55,0xd0,(slot_lo),(slot_hi),0x5e,0xd0

static const ble_uuid128_t UUID_SVC      = BLE_UUID128_INIT(UUID_BYTES(0x01, 0x00));
static const ble_uuid128_t UUID_PORTS    = BLE_UUID128_INIT(UUID_BYTES(0x02, 0x00));
static const ble_uuid128_t UUID_POLICY   = BLE_UUID128_INIT(UUID_BYTES(0x03, 0x00));   // power-on policy
#if CONFIG_APP_BLE_OTA
static const ble_uuid128_t UUID_OTA_CTRL = BLE_UUID128_INIT(UUID_BYTES(0x04, 0x00));
static const ble_uuid128_t UUID_OTA_DATA = BLE_UUID128_INIT(UUID_BYTES(0x05, 0x00));
#endif
static const ble_uuid128_t UUID_INFO     = BLE_UUID128_INIT(UUID_BYTES(0x08, 0x00));   // version + port_count
static const ble_uuid128_t UUID_NAME     = BLE_UUID128_INIT(UUID_BYTES(0x0B, 0x00));   // the user's label
#if CONFIG_APP_BLE_WIFI_SETUP
static const ble_uuid128_t UUID_WIFI     = BLE_UUID128_INIT(UUID_BYTES(0x0C, 0x00));   // station join + status
#endif
#if CONFIG_APP_DEBUG_LOGS
static const ble_uuid128_t UUID_LOGS    = BLE_UUID128_INIT(UUID_BYTES(0x09, 0x00));   // notify: log stream
#endif
#if CONFIG_APP_DEBUG_HOOKS
static const ble_uuid128_t UUID_DEBUG   = BLE_UUID128_INIT(UUID_BYTES(0x0A, 0x00));   // test hooks (BLE.md)
#endif
#if CONFIG_APP_BLE_AUTH_HMAC
static const ble_uuid128_t UUID_COUNTER  = BLE_UUID128_INIT(UUID_BYTES(0x06, 0x00));   // read replay counter
static const ble_uuid128_t UUID_ENROLL   = BLE_UUID128_INIT(UUID_BYTES(0x07, 0x00));   // write secret (window only)
#endif

#define DIS_UUID16_SVC            0x180A
#define DIS_UUID16_SERIAL_NUMBER  0x2A25
#define DIS_UUID16_FW_REVISION    0x2A26
static const ble_uuid16_t UUID_DIS           = BLE_UUID16_INIT(DIS_UUID16_SVC);
static const ble_uuid16_t UUID_SERIAL_NUMBER = BLE_UUID16_INIT(DIS_UUID16_SERIAL_NUMBER);
static const ble_uuid16_t UUID_FW_REVISION   = BLE_UUID16_INIT(DIS_UUID16_FW_REVISION);

// ble_gatts_notify_custom skips CCCD — track subscriptions ourselves.
typedef enum {
    SUB_PORTS = 0,
    SUB_POLICY,
#if CONFIG_APP_DEBUG_LOGS
    SUB_LOGS,
#endif
#if CONFIG_APP_DEBUG_HOOKS
    SUB_DEBUG,
#endif
    SUB_COUNT,
} subscription_id_t;

static uint16_t s_h_chr[SUB_COUNT];

// Conn state mutated by the host task, read by the ports-event path. Generation bumps on
// every store/clear so a captured (slot, gen) snapshot can prove the slot still holds the
// same connection (closes the handle-reuse race).
static portMUX_TYPE s_conns_mux = portMUX_INITIALIZER_UNLOCKED;
static uint16_t s_conns       [MAX_CLIENTS];
static uint32_t s_conn_generation[MAX_CLIENTS];
static bool     s_subscribed  [MAX_CLIENTS][SUB_COUNT];
static bool     s_initial_pending[MAX_CLIENTS][SUB_COUNT];   // freshly-subscribed, push deferred (see defer_initial)

static uint8_t  s_own_addr_type;
static char     s_device_name[DEVICE_ID_LEN];
static port_mask_t s_status_mask;              // current port bitmask, mirrored into adv

static volatile bool   s_ota_active;   // an OTA transfer is open → LED double-blinks
static volatile bool   s_fault;        // a detected fault latches the LED to fast-blink until reconnect
static volatile bool   s_gatt_changed; // force bonded peers to re-discover the GATT after an update
static int (*s_store_write)(int obj_type, const union ble_store_value *val);   // wrapped default NVS write
static int store_write(int obj_type, const union ble_store_value *val);        // installed in on_sync
static bool s_bond_persisted;          // a sec entry was written this pairing → a NEW bond, not a restore

typedef struct {
    uint16_t handle;
    uint8_t  slot;
    uint32_t generation;
} notify_target_t;
_Static_assert(MAX_CLIENTS >= 1 && MAX_CLIENTS <= 255, "MAX_CLIENTS must fit notify_target_t.slot");

static int sub_from_handle(uint16_t attr_handle) {
    for (int i = 0; i < SUB_COUNT; i++) {
        if (s_h_chr[i] == attr_handle) return i;
    }
    return -1;
}

static const char *subscribe_reason(uint8_t reason) {
    switch (reason) {
    case BLE_GAP_SUBSCRIBE_REASON_WRITE:   return "write";
    case BLE_GAP_SUBSCRIBE_REASON_RESTORE: return "restore";   // bonded reconnect re-materialised the CCCD
    case BLE_GAP_SUBSCRIBE_REASON_TERM:    return "term";
    default:                               return "?";
    }
}

static size_t connection_count_locked(void) {
    size_t n = 0;
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] != BLE_HS_CONN_HANDLE_NONE) n++;
    }
    return n;
}

static size_t connection_count(void) {
    portENTER_CRITICAL(&s_conns_mux);
    size_t n = connection_count_locked();
    portEXIT_CRITICAL(&s_conns_mux);
    return n;
}

static bool store_connection(uint16_t handle) {
    if (handle == BLE_HS_CONN_HANDLE_NONE) {
        ESP_LOGE(TAG, "refusing to store sentinel handle");
        return false;
    }
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] == handle) {   // already tracked (a restore's SUBSCRIBE beat CONNECT) — keep state
            portEXIT_CRITICAL(&s_conns_mux);
            return true;
        }
    }
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] == BLE_HS_CONN_HANDLE_NONE) {
            memset(&s_subscribed[i], 0, sizeof s_subscribed[i]);
            s_conn_generation[i]++;
            s_conns[i] = handle;
            portEXIT_CRITICAL(&s_conns_mux);
            return true;
        }
    }
    portEXIT_CRITICAL(&s_conns_mux);
    return false;
}

static void clear_connection(uint16_t handle) {
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] == handle) {
            s_conns[i] = BLE_HS_CONN_HANDLE_NONE;
            s_conn_generation[i]++;
            memset(&s_subscribed[i], 0, sizeof s_subscribed[i]);
            memset(&s_initial_pending[i], 0, sizeof s_initial_pending[i]);
            break;
        }
    }
    portEXIT_CRITICAL(&s_conns_mux);
}

static bool try_set_subscription(uint16_t handle, int sub_id, bool on) {
    bool found = false;
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] == handle) {
            s_subscribed[i][sub_id] = on;
            found = true;
            break;
        }
    }
    portEXIT_CRITICAL(&s_conns_mux);
    return found;
}

static void set_subscription(uint16_t handle, int sub_id, bool on) {
    if (try_set_subscription(handle, sub_id, on)) return;
    // On a bonded reconnect the restored-CCCD SUBSCRIBE can be processed before CONNECT tracks the
    // conn. Track the live conn on first sight, or the subscription drops and — the client's CCCD
    // being already set, it never re-subscribes — notifications stay dead for the whole link.
    struct ble_gap_conn_desc desc;
    if (ble_gap_conn_find(handle, &desc) == 0 && store_connection(handle) &&
        try_set_subscription(handle, sub_id, on)) return;
    ESP_LOGW(TAG, "subscribe for unknown handle=%u sub_id=%d", handle, sub_id);
}

static size_t snapshot_subscribers(subscription_id_t sub, notify_target_t out[MAX_CLIENTS]) {
    size_t n = 0;
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++) {
        if (s_conns[i] != BLE_HS_CONN_HANDLE_NONE && s_subscribed[i][sub]) {
            out[n++] = (notify_target_t){
                .handle = s_conns[i], .slot = (uint8_t)i, .generation = s_conn_generation[i]};
        }
    }
    portEXIT_CRITICAL(&s_conns_mux);
    return n;
}

#if CONFIG_APP_DEBUG_LOGS
static bool has_subscriber(subscription_id_t sub) {
    bool any = false;
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++)
        if (s_conns[i] != BLE_HS_CONN_HANDLE_NONE && s_subscribed[i][sub]) { any = true; break; }
    portEXIT_CRITICAL(&s_conns_mux);
    return any;
}
#endif

static bool target_still_valid(const notify_target_t *t, subscription_id_t sub) {
    bool ok;
    portENTER_CRITICAL(&s_conns_mux);
    ok = (s_conn_generation[t->slot] == t->generation &&
          s_conns[t->slot] == t->handle &&
          s_subscribed[t->slot][sub]);
    portEXIT_CRITICAL(&s_conns_mux);
    return ok;
}

static void notify_subscribers(subscription_id_t sub, const uint8_t *data, size_t len) {
    notify_target_t targets[MAX_CLIENTS];
    size_t n = snapshot_subscribers(sub, targets);
    if (n == 0) return;
    uint16_t attr = s_h_chr[sub];
    for (size_t i = 0; i < n; i++) {
        if (!target_still_valid(&targets[i], sub)) continue;
        struct os_mbuf *om = ble_hs_mbuf_from_flat(data, len);
        if (!om) { ESP_LOGW(TAG, "notify: mbuf alloc failed"); continue; }
        int rc = ble_gatts_notify_custom(targets[i].handle, attr, om);
        if (rc != 0) ESP_LOGW(TAG, "notify rc=%d conn=%u", rc, targets[i].handle);
    }
}

// Largest value pushed at subscribe time: the policy blob or the debug state line.
#define DEBUG_LINE_MAX     64
#define INITIAL_NOTIFY_MAX (BLE_PROTO_POLICY_LEN > DEBUG_LINE_MAX ? BLE_PROTO_POLICY_LEN : DEBUG_LINE_MAX)
_Static_assert(BLE_PROTO_STATUS_LEN <= INITIAL_NOTIFY_MAX, "status mask outgrew the notify buffer");

#if CONFIG_APP_DEBUG_HOOKS
// The strip's observable state as one text line ("led=BREATHE window=open bonds=1 conns=1") — the
// integration suite's oracle. Pushed on subscribe and on every change; see BLE.md `debug`.
static size_t debug_encode_state(uint8_t *buf) {
    int nbonds = 0;
#if CONFIG_APP_BLE_AUTH_BONDED
    ble_addr_t peers[CONFIG_BT_NIMBLE_MAX_BONDS];
    ble_store_util_bonded_peers(peers, &nbonds, CONFIG_BT_NIMBLE_MAX_BONDS);
#endif
    int n = snprintf((char *)buf, DEBUG_LINE_MAX, "led=%s window=%s bonds=%d conns=%u",
                     led_pattern_name(led_current()), pairing_is_open() ? "open" : "closed",
                     nbonds, (unsigned)connection_count());
    if (n <= 0) return 0;
    return (size_t)n < DEBUG_LINE_MAX ? (size_t)n : DEBUG_LINE_MAX - 1;
}

static char s_debug_last[DEBUG_LINE_MAX];   // dedup so blink frames / no-op refreshes stay silent

static void debug_notify_state(void) {
    uint8_t buf[INITIAL_NOTIFY_MAX];
    size_t n = debug_encode_state(buf);
    if (n == 0 || strncmp((char *)buf, s_debug_last, sizeof s_debug_last - 1) == 0) return;
    memcpy(s_debug_last, buf, n);
    s_debug_last[n] = '\0';
    notify_subscribers(SUB_DEBUG, buf, n);
}

static int debug_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)arg;
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {   // read the current state line — a reliable prime,
        uint8_t buf[INITIAL_NOTIFY_MAX];             // since the on-subscribe push is best-effort
        size_t n = debug_encode_state(buf);
        return os_mbuf_append(ctxt->om, buf, n) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    char cmd[DEBUG_CMD_MAX];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, cmd, sizeof cmd - 1, &len) != 0) return BLE_PROTO_ATT_INVALID_LEN;
    cmd[len] = '\0';
    return debug_command(cmd) == ESP_OK ? 0 : BLE_PROTO_ATT_REJECTED;
}
#endif  // CONFIG_APP_DEBUG_HOOKS

// Current value of a notifiable characteristic into buf (>= INITIAL_NOTIFY_MAX); returns length.
static size_t encode_current(subscription_id_t sub, uint8_t *buf) {
    switch (sub) {
    case SUB_PORTS:  return ble_proto_encode_status(buf, api_ports_get());
    case SUB_POLICY: {
        port_power_on_policy_t d[PORTS_COUNT];
        port_power_on_policy_t system;
        api_policy_get(d, &system);
        return ble_proto_encode_policy(buf, d, system);
    }
#if CONFIG_APP_DEBUG_HOOKS
    case SUB_DEBUG:  return debug_encode_state(buf);
#endif
    default:         return 0;
    }
}

// Push the current value to one freshly-subscribed connection, so a subscriber gets state without a
// read — the channel that replaces reads on encrypted characteristics (BlueZ wedges those unbonded).
static void notify_initial(subscription_id_t sub, uint16_t conn) {
    uint8_t buf[INITIAL_NOTIFY_MAX];
    size_t n = encode_current(sub, buf);
    if (n == 0) return;
    struct os_mbuf *om = ble_hs_mbuf_from_flat(buf, n);
    if (om) ble_gatts_notify_custom(conn, s_h_chr[sub], om);
}

// Sending the initial push synchronously from the SUBSCRIBE handler races BlueZ: it goes on-air before
// the CCCD-write ATT response, so the central drops it as unsubscribed and a notify-only load stalls.
// Defer it onto the host queue so it lands after the response. The slot scan re-checks liveness, so a
// connection that drops between subscribe and drain never gets a stale push.
static struct ble_npl_event s_initial_ev;

static void send_initials_cb(struct ble_npl_event *ev) {
    (void)ev;
    struct { uint16_t conn; subscription_id_t sub; } todo[MAX_CLIENTS * SUB_COUNT];
    size_t n = 0;
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++)
        for (int s = 0; s < SUB_COUNT; s++)
            if (s_initial_pending[i][s]) {
                s_initial_pending[i][s] = false;
                if (s_conns[i] != BLE_HS_CONN_HANDLE_NONE)
                    todo[n++] = (typeof(todo[0])){ s_conns[i], (subscription_id_t)s };
            }
    portEXIT_CRITICAL(&s_conns_mux);
    for (size_t j = 0; j < n; j++) notify_initial(todo[j].sub, todo[j].conn);
}

static void defer_initial(uint16_t handle, subscription_id_t sub) {
    portENTER_CRITICAL(&s_conns_mux);
    for (size_t i = 0; i < MAX_CLIENTS; i++)
        if (s_conns[i] == handle) { s_initial_pending[i][sub] = true; break; }
    portEXIT_CRITICAL(&s_conns_mux);
    ble_npl_eventq_put(nimble_port_get_dflt_eventq(), &s_initial_ev);
}

static void signal_fault(void);
static void refresh_led(void);

#if CONFIG_APP_BLE_AUTH_HMAC
#define SIGNED_OVERHEAD (AUTH_COUNTER_LEN + AUTH_TAG_LEN)   // counter ‖ tag appended to every control write

// Control writes are signed: cmd ‖ counter(8 B LE) ‖ tag. Verify in place; the inner command stays
// at the front of buf, its length handed back via cmd_len. Returns an ATT error, or 0 on success.
static int unwrap_signed(const uint8_t *buf, uint16_t len, size_t *cmd_len) {
    if (len < SIGNED_OVERHEAD) return BLE_PROTO_ATT_INVALID_LEN;
    size_t n = (size_t)len - SIGNED_OVERHEAD;
    uint64_t counter = bytes_get_le64(buf + n);
    size_t signed_len = n + AUTH_COUNTER_LEN;   // cmd ‖ counter
    switch (auth_check(NULL, buf, signed_len, counter, buf + signed_len)) {
    case AUTH_OK:      *cmd_len = n; return 0;
    case AUTH_REPLAY:  return BLE_PROTO_ATT_REJECTED;
    case AUTH_STORAGE: return BLE_PROTO_ATT_UNLIKELY;
    default:          return BLE_PROTO_ATT_AUTH_FAILED;   // wrong/unknown key — reject, never invite pairing
    }
}
#define UNWRAP(buf, len, plen) do { int _rc = unwrap_signed((buf), (len), (plen)); if (_rc) return _rc; } while (0)
#else
#define SIGNED_OVERHEAD 0
#define UNWRAP(buf, len, plen) do { *(plen) = (len); } while (0)
#endif

#if CONFIG_APP_BLE_AUTH_BONDED
// Every protected access — read, write, notify — needs a persistent bond, nothing less. The pairing
// window only enables bonding (sm_bonding=1): an unbonded peer's first access returns INSUFFICIENT_AUTHEN,
// which triggers pairing; only once it has actually bonded does it get in. A transient (non-bonding) pair
// never clears this, even inside the window.
static bool peer_is_bonded(uint16_t conn) {
    struct ble_gap_conn_desc desc;
    return ble_gap_conn_find(conn, &desc) == 0 && desc.sec_state.bonded;
}
#define REQUIRE_BONDED(ch) do { if (!peer_is_bonded(ch)) return BLE_ATT_ERR_INSUFFICIENT_AUTHEN; } while (0)
#else
#define REQUIRE_BONDED(ch) ((void)(ch))
#endif

static api_err_t dispatch_ports_cmd(const ble_proto_ports_cmd_t *c) {
    switch (c->op) {
    case BLE_PROTO_OP_ALL_MASK:    return api_ports_apply(c->value);
    case BLE_PROTO_OP_PORT_ON:     return api_port_set(c->arg, true);
    case BLE_PROTO_OP_PORT_OFF:    return api_port_set(c->arg, false);
    case BLE_PROTO_OP_PORT_TOGGLE: return api_port_toggle(c->arg);
    case BLE_PROTO_OP_ALL_ON:      return api_ports_all(true);
    case BLE_PROTO_OP_ALL_OFF:     return api_ports_all(false);
    default:                       return API_ERR_BAD_ARG;   // unreachable: the decoder vets op
    }
}

static int ports_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    REQUIRE_BONDED(ch);                            // bond gates read and write alike
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
        uint8_t buf[BLE_PROTO_STATUS_LEN];
        size_t n = ble_proto_encode_status(buf, api_ports_get());
        return os_mbuf_append(ctxt->om, buf, n) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;

    uint8_t buf[BLE_PROTO_PORTS_CMD_MAX + SIGNED_OVERHEAD];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) {
        ESP_LOGW(TAG, "ports oversized write");
        return BLE_PROTO_ATT_INVALID_LEN;
    }
    size_t cmd_len;
    UNWRAP(buf, len, &cmd_len);
    ble_proto_ports_cmd_t cmd;
    ble_proto_decode_err_t d = ble_proto_decode_ports_cmd(buf, cmd_len, &cmd);
    if (d == BLE_PROTO_DECODE_BAD_LENGTH) return BLE_PROTO_ATT_INVALID_LEN;
    if (d != BLE_PROTO_DECODE_OK) {
        ESP_LOGW(TAG, "ports bad cmd op=0x%02x", buf[0]);
        return BLE_PROTO_ATT_REJECTED;
    }
    ESP_LOGI(TAG, "ports op=0x%02x arg=%u value=0x%08lx",
             cmd.op, cmd.arg, (unsigned long)port_mask_lo32(&cmd.value));
    api_err_t r = dispatch_ports_cmd(&cmd);
    if (r == API_ERR_HARDWARE) signal_fault();   // relay write failed (logged ERROR in ports.c)
    else if (r != API_OK) ESP_LOGW(TAG, "ports rejected op=0x%02x arg=%u", cmd.op, cmd.arg);
    return r == API_OK ? 0 : BLE_PROTO_ATT_REJECTED;
}

static int policy_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    REQUIRE_BONDED(ch);                            // bond gates read and write alike
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
        port_power_on_policy_t d[PORTS_COUNT];
        port_power_on_policy_t system;
        api_policy_get(d, &system);
        uint8_t buf[BLE_PROTO_POLICY_LEN];
        size_t n = ble_proto_encode_policy(buf, d, system);
        return os_mbuf_append(ctxt->om, buf, n) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;

    uint8_t buf[BLE_PROTO_POLICY_LEN + SIGNED_OVERHEAD];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) {
        ESP_LOGW(TAG, "policy oversized write");
        return BLE_PROTO_ATT_INVALID_LEN;
    }
    size_t cmd_len;
    UNWRAP(buf, len, &cmd_len);
    port_power_on_policy_t d[PORTS_COUNT];
    port_power_on_policy_t system;
    ble_proto_decode_err_t derr = ble_proto_decode_policy(buf, cmd_len, d, &system);
    if (derr == BLE_PROTO_DECODE_BAD_LENGTH) return BLE_PROTO_ATT_INVALID_LEN;
    if (derr != BLE_PROTO_DECODE_OK) {
        ESP_LOGW(TAG, "policy bad cmd");
        return BLE_PROTO_ATT_REJECTED;
    }
    if (api_policy_set(d, system) != API_OK) {
        ESP_LOGW(TAG, "policy set failed");
        return BLE_PROTO_ATT_REJECTED;
    }
    return 0;   // subscribers hear it through the API_EVENT_POLICY broadcast
}

#if CONFIG_APP_DEBUG_LOGS
#define LOGS_POOL_RESERVE_PERCENT 50

static int s_log_sink;

// notify-only; no read/write
// A write replays the backlog — clients ask for it since the on-subscribe push is dropped (BLE.md).
static int logs_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)ctxt; (void)arg;
    if (ctxt->op == BLE_GATT_ACCESS_OP_WRITE_CHR) { debug_log_replay(s_log_sink); return 0; }
    return BLE_ATT_ERR_READ_NOT_PERMITTED;
}

// Spare msys_1, which every small ATT PDU draws from, or a log flood starves responses into ATT timeouts.
// Free blocks minus msys_2's capacity is a lower bound on msys_1's.
static bool logs_have_pool_room(void) {
    int msys1_free_min = os_msys_num_free() - CONFIG_BT_NIMBLE_MSYS_2_BLOCK_COUNT;
    return msys1_free_min * 100 > CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT * LOGS_POOL_RESERVE_PERCENT;
}

// Returns false while the pool is short so the drain backs off and retries instead of dropping the chunk.
static bool logs_notify_sink(const uint8_t *data, size_t len) {
    notify_target_t targets[MAX_CLIENTS];
    size_t n = snapshot_subscribers(SUB_LOGS, targets);
    if (n == 0) return true;
    if (!logs_have_pool_room()) return false;
    bool ok = true;
    for (size_t i = 0; i < n; i++) {
        if (!target_still_valid(&targets[i], SUB_LOGS)) continue;
        struct os_mbuf *om = ble_hs_mbuf_from_flat(data, len);
        if (!om) { ok = false; continue; }                    // pool exhausted → backpressure
        if (ble_gatts_notify_custom(targets[i].handle, s_h_chr[SUB_LOGS], om) != 0) ok = false;
    }
    return ok;
}
#endif

// Device/protocol facts, read first on connect: [version][port_count]. Static; no notify, no write.
static int info_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    REQUIRE_BONDED(ch);
    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    uint8_t buf[BLE_PROTO_INFO_LEN];
    size_t n = ble_proto_encode_info(buf);
    return os_mbuf_append(ctxt->om, buf, n) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static int name_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    REQUIRE_BONDED(ch);
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) {
        char name[API_NAME_MAX + 1];
        api_name_get(name);
        return os_mbuf_append(ctxt->om, name, strlen(name)) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
    }
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    uint8_t buf[API_NAME_MAX + SIGNED_OVERHEAD];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) return BLE_PROTO_ATT_INVALID_LEN;
    size_t name_len;
    UNWRAP(buf, len, &name_len);
    api_err_t r = api_name_set((const char *)buf, name_len);
    if (r == API_ERR_BAD_ARG) {
        ESP_LOGW(TAG, "name rejected len=%u", (unsigned)name_len);
        return BLE_PROTO_ATT_REJECTED;
    }
    return r == API_OK ? 0 : BLE_PROTO_ATT_UNLIKELY;
}

#if CONFIG_APP_BLE_WIFI_SETUP
#define WIFI_SETUP_MAX  (1 + WIFI_SSID_MAX + WIFI_PSK_MAX)   // [ssid_len][ssid][psk]
#define WIFI_STATUS_LEN 7                                    // [mode][state][error][ipv4]

static int wifi_status_read(struct os_mbuf *om) {
    wifi_status_t st;
    wifi_get_status(&st);
    uint8_t buf[WIFI_STATUS_LEN] = { st.mode, st.state, st.last_error };
    memcpy(&buf[3], &st.ip, sizeof st.ip);   // network order: the address's bytes as written
    return os_mbuf_append(om, buf, sizeof buf) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

// Takes the bytes apart into nul-terminated strings; false on a bad layout or an embedded nul.
static bool wifi_setup_decode(const uint8_t *buf, size_t len, char ssid[WIFI_SSID_MAX + 1], char psk[WIFI_PSK_MAX + 1]) {
    if (len < 1) return false;
    size_t ssid_len = buf[0], psk_len = len - 1 - ssid_len;
    if (ssid_len > len - 1 || ssid_len > WIFI_SSID_MAX || psk_len > WIFI_PSK_MAX) return false;
    if (memchr(&buf[1], '\0', len - 1)) return false;
    memcpy(ssid, &buf[1], ssid_len);
    ssid[ssid_len] = '\0';
    memcpy(psk, &buf[1 + ssid_len], psk_len);
    psk[psk_len] = '\0';
    return true;
}

static int wifi_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    REQUIRE_BONDED(ch);
    if (ctxt->op == BLE_GATT_ACCESS_OP_READ_CHR) return wifi_status_read(ctxt->om);
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    uint8_t buf[WIFI_SETUP_MAX + SIGNED_OVERHEAD];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) return BLE_PROTO_ATT_INVALID_LEN;
    size_t setup_len;
    UNWRAP(buf, len, &setup_len);
    char ssid[WIFI_SSID_MAX + 1], psk[WIFI_PSK_MAX + 1];
    bool decoded = wifi_setup_decode(buf, setup_len, ssid, psk);
    wifi_result_t r = decoded ? wifi_join(ssid, psk) : WIFI_ERR_BAD_ARG;
    memset(psk, 0, sizeof psk);
    memset(buf, 0, sizeof buf);
    if (r == WIFI_ERR_BAD_ARG) {
        ESP_LOGW(TAG, "wifi setup rejected len=%u", (unsigned)setup_len);
        return BLE_PROTO_ATT_REJECTED;
    }
    if (r == WIFI_OK) ESP_LOGI(TAG, "wifi setup ssid=%s", ssid);
    return r == WIFI_OK ? 0 : BLE_PROTO_ATT_UNLIKELY;
}
#endif

static int serial_number_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    return os_mbuf_append(ctxt->om, s_device_name, strlen(s_device_name)) == 0
        ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static int fw_revision_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    const char *v = ota_version();
    return os_mbuf_append(ctxt->om, v, strlen(v)) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static const char OTA_OWNER = 0;   // only its address matters: BLE's token for ota sessions

#if CONFIG_APP_BLE_OTA

static int ota_ctrl_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    REQUIRE_BONDED(ch);

    uint8_t buf[5 + SIGNED_OVERHEAD];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) return BLE_PROTO_ATT_INVALID_LEN;
    size_t cmd_len;
    UNWRAP(buf, len, &cmd_len);
    if (cmd_len < 1) return BLE_PROTO_ATT_INVALID_LEN;
    ota_result_t r;
    switch (buf[0]) {
    case OTA_OP_BEGIN:
        if (cmd_len != 5) return BLE_PROTO_ATT_INVALID_LEN;
        r = ota_begin(&OTA_OWNER, bytes_get_le32(&buf[1]));
        if (r == OTA_RESULT_OK) { s_ota_active = true; refresh_led(); }
        break;
    case OTA_OP_END:    // an early END leaves the session open: the flasher may send the rest
        r = ota_end(&OTA_OWNER);
        s_ota_active = r == OTA_RESULT_INCOMPLETE;
        refresh_led();
        break;
    case OTA_OP_ABORT:  ota_abort(&OTA_OWNER); r = OTA_RESULT_OK; s_ota_active = false; refresh_led(); break;
    case OTA_OP_REBOOT: esp_restart(); return 0;        // never returns on device; client sees a drop
    default:            ESP_LOGW(TAG, "ota unknown op=0x%02x", buf[0]); return BLE_PROTO_ATT_REJECTED;
    }
    if (r != OTA_RESULT_OK) ESP_LOGW(TAG, "ota op=0x%02x result=%d", buf[0], r);
    return r == OTA_RESULT_OK ? 0 : BLE_PROTO_ATT_REJECTED;
}

static int ota_data_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    REQUIRE_BONDED(ch);
    static uint8_t buf[512 + SIGNED_OVERHEAD];   // static, not stack: keeps ~½ KB off the 4 KB host task (serialized ATT)
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, buf, sizeof buf, &len) != 0) return BLE_PROTO_ATT_INVALID_LEN;
    size_t cmd_len;
    UNWRAP(buf, len, &cmd_len);
    ota_result_t r = ota_write(&OTA_OWNER, buf, cmd_len);
    if (r != OTA_RESULT_OK) ESP_LOGW(TAG, "ota data write result=%d", r);
    return r == OTA_RESULT_OK ? 0 : BLE_PROTO_ATT_REJECTED;
}
#endif  // CONFIG_APP_BLE_OTA

#if CONFIG_APP_BLE_AUTH_HMAC
// Read → the highest counter the strip has honoured (8 B LE). Clients read this to resync their
// per-command counter to `+ 1` after a reboot or a fresh install. Not secret; open to all.
static int counter_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    uint8_t buf[AUTH_COUNTER_LEN];
    bytes_put_le64(buf, auth_counter());
    return os_mbuf_append(ctxt->om, buf, sizeof buf) == 0 ? 0 : BLE_ATT_ERR_INSUFFICIENT_RES;
}

// Write a 32-byte secret — accepted only while the enrollment window is open.
static int enroll_access(uint16_t ch, uint16_t ah, struct ble_gatt_access_ctxt *ctxt, void *arg) {
    (void)ch; (void)ah; (void)arg;
    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) return BLE_ATT_ERR_REQ_NOT_SUPPORTED;
    if (!pairing_claim()) {
        ESP_LOGW(TAG, "enroll rejected: window closed or spent");
        return BLE_PROTO_ATT_REJECTED;   // a shut window is a state refusal, not a pairing prompt
    }
    uint8_t secret[AUTH_SECRET_LEN];
    uint16_t len = 0;
    if (ble_hs_mbuf_to_flat(ctxt->om, secret, sizeof secret, &len) != 0 || len != AUTH_SECRET_LEN) {
        ESP_LOGW(TAG, "enroll rejected: bad length %u", len);
        pairing_unclaim();
        return BLE_PROTO_ATT_INVALID_LEN;
    }
    if (auth_enroll(secret) != ESP_OK) {
        pairing_unclaim();
        return BLE_ATT_ERR_INSUFFICIENT_RES;   // table full, or NVS
    }
    pairing_close("enrolled");   // mirror bonding: one credential per window
    return 0;
}
#endif

static const struct ble_gatt_chr_def s_dis_chrs[] = {
    { .uuid = &UUID_SERIAL_NUMBER.u, .access_cb = serial_number_access, .flags = BLE_GATT_CHR_F_READ },
    { .uuid = &UUID_FW_REVISION.u,   .access_cb = fw_revision_access,   .flags = BLE_GATT_CHR_F_READ },
    { 0 }
};

static const struct ble_gatt_chr_def s_custom_chrs[] = {
    { .uuid = &UUID_PORTS.u, .access_cb = ports_access,
      .flags = CTRL_READ | CTRL_WRITE | BLE_GATT_CHR_F_NOTIFY, .val_handle = &s_h_chr[SUB_PORTS] },
    { .uuid = &UUID_POLICY.u, .access_cb = policy_access,
      .flags = CTRL_READ | CTRL_WRITE | BLE_GATT_CHR_F_NOTIFY, .val_handle = &s_h_chr[SUB_POLICY] },
#if CONFIG_APP_BLE_OTA
    { .uuid = &UUID_OTA_CTRL.u, .access_cb = ota_ctrl_access, .flags = CTRL_WRITE },
    { .uuid = &UUID_OTA_DATA.u, .access_cb = ota_data_access, .flags = CTRL_WRITE },
#endif
    { .uuid = &UUID_INFO.u,     .access_cb = info_access,     .flags = CTRL_READ },
    { .uuid = &UUID_NAME.u,     .access_cb = name_access,     .flags = CTRL_READ | CTRL_WRITE },
#if CONFIG_APP_BLE_WIFI_SETUP
    { .uuid = &UUID_WIFI.u,     .access_cb = wifi_access,     .flags = CTRL_READ | CTRL_WRITE },
#endif
#if CONFIG_APP_DEBUG_LOGS
    { .uuid = &UUID_LOGS.u, .access_cb = logs_access,
      .flags = BLE_GATT_CHR_F_NOTIFY | BLE_GATT_CHR_F_WRITE, .val_handle = &s_h_chr[SUB_LOGS] },
#endif
#if CONFIG_APP_DEBUG_HOOKS
    { .uuid = &UUID_DEBUG.u, .access_cb = debug_access,
      .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_NOTIFY,
      .val_handle = &s_h_chr[SUB_DEBUG] },
#endif
#if CONFIG_APP_BLE_AUTH_HMAC
    { .uuid = &UUID_COUNTER.u, .access_cb = counter_access, .flags = BLE_GATT_CHR_F_READ },
    { .uuid = &UUID_ENROLL.u,  .access_cb = enroll_access,  .flags = BLE_GATT_CHR_F_WRITE },
#endif
    { 0 }
};

static const struct ble_gatt_svc_def s_svcs[] = {
    { .type = BLE_GATT_SVC_TYPE_PRIMARY, .uuid = &UUID_DIS.u, .characteristics = s_dis_chrs },
    { .type = BLE_GATT_SVC_TYPE_PRIMARY, .uuid = &UUID_SVC.u, .characteristics = s_custom_chrs },
    { 0 }
};

static int on_gap_event(struct ble_gap_event *event, void *arg);

// Push ble-owned indicator inputs to led.c, which resolves them (with app.c's armed state) into a pattern.
static void refresh_led(void) {
    led_set_fault(s_fault);
    led_set_ota(LED_LINK_BLE, s_ota_active);
    led_set_connected(LED_LINK_BLE, connection_count() > 0);
#if CONFIG_APP_DEBUG_HOOKS
    debug_notify_state();   // every observable transition routes through here (conns/window/ota/fault)
#endif
}

static void signal_fault(void) {
    s_fault = true;
    refresh_led();
}

// Advert settings byte (mfg[2]): the security mode, readable without connecting — so a client never
// touches an encrypted characteristic before bonding (BlueZ #21 hang), nor reads the mode off a GATT
// table whose discovery may be cut short. Bit 1 finds the strip whose button was just pressed; bit 3
// tells a hub to reach the strip over its LAN instead.
#define ADV_SETTINGS_BONDED      0x01
#define ADV_SETTINGS_WINDOW_OPEN 0x02
#define ADV_SETTINGS_HMAC        0x04
#define ADV_SETTINGS_WIFI        0x08
#if CONFIG_APP_BLE_AUTH_BONDED
#define ADV_SETTINGS_SECURITY ADV_SETTINGS_BONDED
#elif CONFIG_APP_BLE_AUTH_HMAC
#define ADV_SETTINGS_SECURITY ADV_SETTINGS_HMAC
#else
#define ADV_SETTINGS_SECURITY 0x00
#endif
#if CONFIG_APP_HAS_WIFI
#define ADV_SETTINGS_BYTE (ADV_SETTINGS_SECURITY | ADV_SETTINGS_WIFI)
#else
#define ADV_SETTINGS_BYTE ADV_SETTINGS_SECURITY
#endif

// Status rides the advert only while it fits the 31-byte budget: at >16 ports its ceil(N/8) mask needs
// 3+ bytes and would overflow, so it's auto-dropped and clients read status over the connection instead.
#if CONFIG_APP_ADV_STATUS_BYTE && CONFIG_APP_PORTS_COUNT <= BLE_PROTO_ADV_STATUS_MAX
#define ADV_STATUS_IN_ADVERT 1
#elif CONFIG_APP_ADV_STATUS_BYTE
#define ADV_STATUS_IN_ADVERT 0
#warning "advert status auto-disabled: CONFIG_APP_PORTS_COUNT exceeds the 16-port advert budget; status is served over the connection (CHR_PORTS) instead"
#else
#define ADV_STATUS_IN_ADVERT 0
#endif

// Manufacturer data: 0xFFFF (no-company test id) ‖ settings byte ‖ optional status mask (ceil(N/8) LE,
// ≤16 ports). Name + mfg fit the 31-byte primary advert (flags 3 + name 21 + mfg 6..7).
static int set_primary_adv_fields(void) {
    uint8_t settings = ADV_SETTINGS_BYTE | (pairing_is_open() ? ADV_SETTINGS_WINDOW_OPEN : 0);
    uint8_t mfg[3 + BLE_PROTO_STATUS_LEN] = { 0xFF, 0xFF, settings };
    uint8_t mfg_len = 3;
#if ADV_STATUS_IN_ADVERT
    mfg_len += (uint8_t)ble_proto_encode_status(&mfg[3], s_status_mask);
#endif
    struct ble_hs_adv_fields fields = {
        .flags            = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP,
        .name             = (uint8_t *)s_device_name,
        .name_len         = (uint8_t)strlen(s_device_name),
        .name_is_complete = 1,
        .mfg_data         = mfg,
        .mfg_data_len     = mfg_len,
    };
    return ble_gap_adv_set_fields(&fields);
}

static void refresh_adv(void) {
    if (!ble_gap_adv_active()) return;
    int rc = set_primary_adv_fields();
    if (rc != 0) ESP_LOGW(TAG, "adv refresh rc=%d", rc);
}

static void start_advertising(void) {
    if (ble_gap_adv_active()) return;
    if (connection_count() >= MAX_CLIENTS) {
        ESP_LOGI(TAG, "advertising paused: %u/%u slots full",
                 (unsigned)connection_count(), MAX_CLIENTS);
        return;
    }
    int rc = set_primary_adv_fields();
    if (rc != 0) { ESP_LOGE(TAG, "adv_set_fields rc=%d", rc); return; }
    struct ble_gap_adv_params adv_params = {
        .conn_mode = BLE_GAP_CONN_MODE_UND,
        .disc_mode = BLE_GAP_DISC_MODE_GEN,
        .itvl_min  = ADV_INTERVAL_UNITS,
        .itvl_max  = ADV_INTERVAL_UNITS,
    };
    rc = ble_gap_adv_start(s_own_addr_type, NULL, BLE_HS_FOREVER, &adv_params, on_gap_event, NULL);
    if (rc != 0) { ESP_LOGE(TAG, "adv_start rc=%d", rc); return; }
    ESP_LOGI(TAG, "advertising as %s (%u/%u slots used)",
             s_device_name, (unsigned)connection_count(), MAX_CLIENTS);
}

static void on_api_event(const api_event_t *event) {
    uint8_t buf[INITIAL_NOTIFY_MAX];
    if (event->kind == API_EVENT_POLICY) {
        notify_subscribers(SUB_POLICY, buf, encode_current(SUB_POLICY, buf));
        return;
    }
    if (event->kind != API_EVENT_PORTS) return;
    s_status_mask = event->ports;
    ESP_LOGI(TAG, "ports state=0x%08lx", (unsigned long)port_mask_lo32(&event->ports));   // authoritative state after any change
    notify_subscribers(SUB_PORTS, buf, ble_proto_encode_status(buf, event->ports));
    refresh_adv();
}

static int on_gap_event(struct ble_gap_event *event, void *arg) {
    (void)arg;
    switch (event->type) {
    case BLE_GAP_EVENT_CONNECT: {
        // On a peripheral, connect.status carries the Read-Remote-Features result, not link liveness —
        // BlueZ reports 0x1A (UNSUPP_REM_FEATURE) on a perfectly live link where macOS reports 0. Trust
        // ble_gap_conn_find, or the link is dropped from s_conns and notify can never reach it.
        struct ble_gap_conn_desc desc;
        if (ble_gap_conn_find(event->connect.conn_handle, &desc) == 0) {
            if (event->connect.status != 0)
                ESP_LOGW(TAG, "conn=%u live despite link-proc status=%d",
                         event->connect.conn_handle, event->connect.status);
            if (!store_connection(event->connect.conn_handle)) {
                ESP_LOGW(TAG, "no free slot for handle=%u — terminating", event->connect.conn_handle);
                ble_gap_terminate(event->connect.conn_handle, BLE_ERR_CONN_REJ_RESOURCES);
            } else {
                struct ble_gap_upd_params p = {
                    .itvl_min            = CONN_INT_MIN_UNITS,
                    .itvl_max            = CONN_INT_MAX_UNITS,
                    .latency             = 0,
                    .supervision_timeout = SUPERVISION_UNITS,
                };
                int rc = ble_gap_update_params(event->connect.conn_handle, &p);
                if (rc != 0) ESP_LOGW(TAG, "update_params rc=%d conn=%u", rc, event->connect.conn_handle);
                s_fault = false;   // a working connection clears a latched fault
                const uint8_t *a = desc.peer_ota_addr.val;   // type 0=public, 1=random (RPA if top bits 0b01)
                ESP_LOGI(TAG, "conn_handle=%u connected from %02x:%02x:%02x:%02x:%02x:%02x type=%u (%u/%u slots used)",
                         event->connect.conn_handle, a[5], a[4], a[3], a[2], a[1], a[0],
                         desc.peer_ota_addr.type, (unsigned)connection_count(), MAX_CLIENTS);
            }
        } else {
            ESP_LOGW(TAG, "connect failed status=%d (no live conn)", event->connect.status);
        }
        refresh_led();
        start_advertising();
        break;
    }

    case BLE_GAP_EVENT_DISCONNECT:
        clear_connection(event->disconnect.conn.conn_handle);
#if CONFIG_APP_DEBUG_LOGS
        debug_log_set_active(s_log_sink, has_subscriber(SUB_LOGS));   // last log subscriber may have dropped
#endif
        if (s_ota_active && connection_count() == 0) {   // flasher left → drop the half-finished flash
            ota_abort(&OTA_OWNER);
            s_ota_active = false;
        }
        // BLE_HS_HCI_ERR wraps the HCI reason in the low byte; 0x3d = MIC failure = the bonded link's
        // stored key didn't match → the classic broken-bond signature, so flag it loud.
        if ((event->disconnect.reason & 0xff) == 0x3d)
            ESP_LOGW(TAG, "conn_handle=%u disconnected: MIC failure (stale/mismatched bond key) (%u/%u slots used)",
                     event->disconnect.conn.conn_handle, (unsigned)connection_count(), MAX_CLIENTS);
        else
            ESP_LOGI(TAG, "conn_handle=%u disconnected reason=0x%02x (%u/%u slots used)",
                     event->disconnect.conn.conn_handle, event->disconnect.reason & 0xff,
                     (unsigned)connection_count(), MAX_CLIENTS);
        refresh_led();
        start_advertising();
        break;

    case BLE_GAP_EVENT_CONN_UPDATE_REQ:
        event->conn_update_req.self_params->itvl_min            = CONN_INT_MIN_UNITS;
        event->conn_update_req.self_params->itvl_max            = CONN_INT_MAX_UNITS;
        event->conn_update_req.self_params->latency             = 0;
        event->conn_update_req.self_params->supervision_timeout = SUPERVISION_UNITS;
        break;

    case BLE_GAP_EVENT_ENC_CHANGE: {
        // PARING_COMPLETE fires on a restore too, so the honest signal is the persist: a NEW bond wrote a sec
        // entry this pairing (s_bond_persisted); a restore wrote nothing. bonded=0 = encrypted, not bonded.
        struct ble_gap_conn_desc desc;
        int bonded = ble_gap_conn_find(event->enc_change.conn_handle, &desc) == 0 ? desc.sec_state.bonded : -1;
        bool fresh = s_bond_persisted;
        s_bond_persisted = false;
        if (event->enc_change.status != 0)
            ESP_LOGW(TAG, "enc_change conn=%u failed status=%d",
                     event->enc_change.conn_handle, event->enc_change.status);
        else if (bonded > 0) {
            ESP_LOGI(TAG, "enc_change conn=%u bonded=1 ok (%s)",
                     event->enc_change.conn_handle, fresh ? "new bond" : "restored");
#if PAIRING_ENABLED
            if (fresh) pairing_close("new bond");   // one new bond admitted, then the window shuts
#endif
        } else
            ESP_LOGI(TAG, "enc_change conn=%u bonded=%d ok", event->enc_change.conn_handle, bonded);
        break;
    }

    case BLE_GAP_EVENT_PARING_COMPLETE:   // NimBLE's spelling (sic). Precedes the ENC_CHANGE that reports
                                          // success and shuts the window (persist runs between the two), so
                                          // here only a failure is worth a line.
        if (event->pairing_complete.status != 0)
            ESP_LOGW(TAG, "pairing conn=%u failed status=%d",
                     event->pairing_complete.conn_handle, event->pairing_complete.status);
        break;

#if CONFIG_APP_BLE_AUTH_BONDED
    case BLE_GAP_EVENT_REPEAT_PAIRING: {
        // A bonded peer is pairing again (its host cleared the bond, e.g. "forget device"). Re-bond only
        // inside the window — drop the stale bond and retry; outside it, keep the bond and refuse.
        ESP_LOGI(TAG, "repeat_pairing conn=%u window=%d", event->repeat_pairing.conn_handle,
                 (int)pairing_is_open());
        if (!pairing_is_open()) return BLE_GAP_REPEAT_PAIRING_IGNORE;
        struct ble_gap_conn_desc desc;
        if (ble_gap_conn_find(event->repeat_pairing.conn_handle, &desc) == 0)
            ble_store_util_delete_peer(&desc.peer_id_addr);
        return BLE_GAP_REPEAT_PAIRING_RETRY;
    }
#endif

    case BLE_GAP_EVENT_MTU:
        ESP_LOGI(TAG, "mtu conn=%u value=%u", event->mtu.conn_handle, event->mtu.value);
        break;

    case BLE_GAP_EVENT_SUBSCRIBE: {
        int sub = sub_from_handle(event->subscribe.attr_handle);
        bool wants = event->subscribe.cur_notify || event->subscribe.cur_indicate;
        bool refused = false;
        if (sub >= 0) {
#if CONFIG_APP_BLE_AUTH_BONDED
            // Notify follows the read policy: ports/policy are bonded-read, so don't stream them to a peer
            // that couldn't read them. NimBLE's CCCD permission is global (can't gate per-char), so enforce
            // it here by not tracking the subscription. logs is the deliberate exception — open so you can
            // connect unbonded and watch the bonding handshake itself.
            bool open_char = false;
#if CONFIG_APP_DEBUG_LOGS
            open_char = (sub == SUB_LOGS);
#endif
#if CONFIG_APP_DEBUG_HOOKS
            open_char = open_char || (sub == SUB_DEBUG);   // tests drive an unbonded strip through bonding
#endif
            refused = wants && !open_char && !peer_is_bonded(event->subscribe.conn_handle);
            if (refused) wants = false;
#endif
            set_subscription(event->subscribe.conn_handle, sub, wants);
            if (wants) defer_initial(event->subscribe.conn_handle, sub);   // push after the CCCD ack
#if CONFIG_APP_DEBUG_LOGS
            if (sub == SUB_LOGS)
                debug_log_set_active(s_log_sink, has_subscriber(SUB_LOGS));
#endif
        }
        if (refused)
            ESP_LOGW(TAG, "subscribe conn=%u attr=%u sub_id=%d refused: not bonded",
                     event->subscribe.conn_handle, event->subscribe.attr_handle, sub);
        else
            ESP_LOGI(TAG, "subscribe conn=%u attr=%u notify=%d sub_id=%d reason=%s",
                     event->subscribe.conn_handle, event->subscribe.attr_handle,
                     event->subscribe.cur_notify, sub, subscribe_reason(event->subscribe.reason));
        break;
    }

    default: break;
    }
    return 0;
}

#if PAIRING_ENABLED
static void on_pairing_change(bool open) {
#if CONFIG_APP_BLE_AUTH_BONDED
    ble_hs_cfg.sm_bonding = open;   // persist a bond only for a pair that completes inside the window
#endif
    refresh_led();
    if (open) start_advertising();
    refresh_adv();   // the window bit
}
#endif

void ble_announce_gatt_change(void) {
    s_gatt_changed = true;
    ble_svc_gatt_changed(1, 0xffff);   // queued for bonded peers; delivered on their next connect
}

static void on_sync(void) {
    int rc = ble_hs_id_infer_auto(0, &s_own_addr_type);   // advertise the public identity; bonds key on it
    if (rc != 0) { ESP_LOGE(TAG, "infer_auto rc=%d", rc); return; }
#if CONFIG_APP_BLE_AUTH_BONDED
    // restore_irks() loaded stored peer IRKs into the controller resolving list just before this; turn on
    // resolution so a bonded peer reconnecting from a rotating RPA resolves to its bond instead of re-pairing.
    rc = ble_hs_pvcy_set_resolve_enabled(1);
    if (rc != 0) ESP_LOGW(TAG, "resolve_enable rc=%d", rc);
    ble_addr_t bonded[CONFIG_BT_NIMBLE_MAX_BONDS];
    int nbonds = 0;
    if (ble_store_util_bonded_peers(bonded, &nbonds, CONFIG_BT_NIMBLE_MAX_BONDS) == 0)
        ESP_LOGI(TAG, "bonds %d/%d", nbonds, CONFIG_BT_NIMBLE_MAX_BONDS);   // full pool = next pair evicts
#endif
#if CONFIG_BT_NIMBLE_NVS_PERSIST
    // Wrap the store cb here, not in ble_init: startup's privacy setup re-registers the default over any earlier
    // wrap. Init only if that didn't run (privacy off). The wrapper flags a new bond's sec-persist for ENC_CHANGE.
    if (ble_hs_cfg.store_write_cb == NULL) ble_store_config_init();
    if (ble_hs_cfg.store_write_cb != store_write) {
        s_store_write = ble_hs_cfg.store_write_cb;
        ble_hs_cfg.store_write_cb = store_write;
    }
#endif
    rc = ble_svc_gap_device_name_set(s_device_name);
    if (rc != 0) ESP_LOGW(TAG, "device_name_set rc=%d", rc);
    if (s_gatt_changed) ble_svc_gatt_changed(1, 0xffff);   // re-assert across a host re-sync
    start_advertising();
    refresh_led();
}

static void on_reset(int reason) {
    ESP_LOGW(TAG, "host reset reason=%d", reason);
    signal_fault();
}

static void host_task(void *arg) {
    (void)arg;
    nimble_port_run();
    nimble_port_freertos_deinit();
}

// Wrap the NVS store: a persisted sec entry means a NEW bond just formed (a restore persists nothing). That
// is the precise signal to shut the pairing window — and to render "new bond" vs "restored" at ENC_CHANGE.
// NimBLE re-persists identical CCCD/CSFC entries on every bonded reconnect (the backend syncs by
// delete + rewrite, no same-value check) — flash writes proportional to reconnect count. Skip writes
// whose payload matches the stored entry. Read via the raw cb: ble_store_write() holds ble_hs_lock
// around this wrapper, so ble_store_read() here would deadlock.
static bool addr_eq(const ble_addr_t *a, const ble_addr_t *b) {
    return a->type == b->type && memcmp(a->val, b->val, sizeof a->val) == 0;
}

static bool store_entry_unchanged(int obj_type, const union ble_store_value *val) {
    if (ble_hs_cfg.store_read_cb == NULL) return false;
    union ble_store_key key = {0};
    union ble_store_value cur = {0};
    switch (obj_type) {
    case BLE_STORE_OBJ_TYPE_CCCD:
        key.cccd.peer_addr      = val->cccd.peer_addr;
        key.cccd.chr_val_handle = val->cccd.chr_val_handle;
        return ble_hs_cfg.store_read_cb(obj_type, &key, &cur) == 0 &&
               addr_eq(&cur.cccd.peer_addr, &val->cccd.peer_addr) &&
               cur.cccd.chr_val_handle == val->cccd.chr_val_handle &&
               cur.cccd.flags == val->cccd.flags &&
               cur.cccd.value_changed == val->cccd.value_changed;
    case BLE_STORE_OBJ_TYPE_CSFC:
        key.csfc.peer_addr = val->csfc.peer_addr;
        return ble_hs_cfg.store_read_cb(obj_type, &key, &cur) == 0 &&
               addr_eq(&cur.csfc.peer_addr, &val->csfc.peer_addr) &&
               memcmp(cur.csfc.csfc, val->csfc.csfc, sizeof cur.csfc.csfc) == 0;
    default:
        return false;   // sec/IRK: fresh keys are never identical — always write
    }
}

static bool is_sec(int obj_type) {
    return obj_type == BLE_STORE_OBJ_TYPE_OUR_SEC || obj_type == BLE_STORE_OBJ_TYPE_PEER_SEC;
}

static int store_write(int obj_type, const union ble_store_value *val) {
    if (store_entry_unchanged(obj_type, val)) return 0;   // same value already stored: spare the flash
#if CONFIG_APP_BLE_AUTH_BONDED
    bool claims = is_sec(obj_type) && !s_bond_persisted;
    if (claims && !pairing_claim()) {   // a secret sent over Wi-Fi took it
        ESP_LOGW(TAG, "bond refused: this window admitted a credential already");
        return BLE_HS_EREJECT;
    }
#endif
    int rc = s_store_write(obj_type, val);
    if (rc != 0) {   // a silent persist failure = a bond that evaporates on disconnect; make it loud
        ESP_LOGW(TAG, "store write failed obj_type=%d rc=%d", obj_type, rc);
#if CONFIG_APP_BLE_AUTH_BONDED
        if (claims) pairing_unclaim();   // nothing was admitted: the window stays usable
#endif
        return rc;
    }
    if (obj_type == BLE_STORE_OBJ_TYPE_CCCD || obj_type == BLE_STORE_OBJ_TYPE_CSFC)
        ESP_LOGI(TAG, "descriptor persisted obj_type=%d", obj_type);   // a genuine flash write, not a dedup skip
    if (is_sec(obj_type))
        s_bond_persisted = true;   // a NEW bond (not a restore); ENC_CHANGE reads this to shut the window
    return rc;
}

// Store pools are finite (MAX_BONDS sec entries, MAX_CCCDS descriptors); unhandled, an overflow fails
// the persist SILENTLY — the pair looks bonded live but vanishes on disconnect. Sec overflow evicts the
// oldest bond (the hmac secret table's rolling-allow-list policy; only reachable in-window, where new
// bonds form). A CCCD overflow drops just the descriptor — never trade a bond for a subscription.
static int store_status(struct ble_store_status_event *event, void *arg) {
    (void)arg;
    if (event->event_code != BLE_STORE_EVENT_OVERFLOW) return 0;   // FULL = pre-check; overflow decides
    switch (event->overflow.obj_type) {
    case BLE_STORE_OBJ_TYPE_OUR_SEC:
    case BLE_STORE_OBJ_TYPE_PEER_SEC:
        ESP_LOGW(TAG, "bond store full — evicting oldest peer");
        return ble_gap_unpair_oldest_peer();
    default:
        ESP_LOGW(TAG, "store overflow obj_type=%d — entry dropped", event->overflow.obj_type);
        return BLE_HS_ENOMEM;
    }
}

esp_err_t ble_init(const char *device_name) {
    strncpy(s_device_name, device_name, sizeof s_device_name - 1);
    s_device_name[sizeof s_device_name - 1] = '\0';
    for (size_t i = 0; i < MAX_CLIENTS; i++) s_conns[i] = BLE_HS_CONN_HANDLE_NONE;
    s_status_mask = api_ports_get();
    s_fault = false;
    s_ota_active = false;
    s_bond_persisted = false;
    s_gatt_changed = false;
    esp_err_t err = nimble_port_init();
    if (err != ESP_OK) { ESP_LOGE(TAG, "nimble_port_init err=%d", err); return err; }

    ble_hs_cfg.sync_cb  = on_sync;
    ble_hs_cfg.reset_cb = on_reset;
    ble_hs_cfg.sm_sc            = 1;
    ble_hs_cfg.sm_mitm          = 0;                            // Just Works (no display/keypad)
    ble_hs_cfg.sm_io_cap        = BLE_HS_IO_NO_INPUT_OUTPUT;
    ble_hs_cfg.sm_bonding       = 0;                            // off by default; the pairing window flips it to 1 so only an in-window pair bonds
    // ENC = the LTK; ID = identity (IRK + addr). We distribute our identity so the central records a
    // reusable bond (else it re-pairs every reconnect), and request the peer's IRK so the controller can
    // resolve a rotating-RPA central back to its bond on reconnect. Own address stays public.
    ble_hs_cfg.sm_our_key_dist  = BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;
    ble_hs_cfg.sm_their_key_dist= BLE_SM_PAIR_KEY_DIST_ENC | BLE_SM_PAIR_KEY_DIST_ID;

    ble_svc_gap_init();
    ble_svc_gatt_init();

#if CONFIG_BT_NIMBLE_NVS_PERSIST
    ble_hs_cfg.store_status_cb = store_status;   // NULL default fails full-pool persists silently
    // store init + write-cb wrap live in on_sync (once, after startup's privacy re-init), not here.
#endif

    int rc = ble_gatts_count_cfg(s_svcs);
    if (rc != 0) { ESP_LOGE(TAG, "gatts_count_cfg rc=%d", rc); return ESP_FAIL; }
    rc = ble_gatts_add_svcs(s_svcs);
    if (rc != 0) { ESP_LOGE(TAG, "add_svcs rc=%d", rc); return ESP_FAIL; }

    ble_npl_event_init(&s_initial_ev, send_initials_cb, NULL);
    if (!api_subscribe(on_api_event)) { ESP_LOGE(TAG, "api subscriber list full"); return ESP_ERR_NO_MEM; }
#if CONFIG_APP_DEBUG_HOOKS
    s_debug_last[0] = '\0';
    if (!debug_add_observer(debug_notify_state)) { ESP_LOGE(TAG, "debug observer list full"); return ESP_ERR_NO_MEM; }
#endif
#if CONFIG_APP_DEBUG_LOGS
    ESP_RETURN_ON_ERROR(debug_log_add_sink(logs_notify_sink, &s_log_sink), TAG, "log sink");
#endif

#if PAIRING_ENABLED
    if (!pairing_add_observer(on_pairing_change)) { ESP_LOGE(TAG, "pairing observer list full"); return ESP_ERR_NO_MEM; }
#endif

    nimble_port_freertos_init(host_task);

    ESP_LOGI(TAG, "init max_clients=%u", MAX_CLIENTS);
    return ESP_OK;
}
