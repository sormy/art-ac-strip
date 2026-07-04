#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "esp_err.h"
#include "host/ble_gap.h"
#include "host/ble_gatt.h"
#include "host/ble_hs.h"
#include "nimble/nimble_port.h"
#include "nimble/nimble_port_freertos.h"
#include "os/os_mbuf.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"

// ---- ble_hs_cfg ------------------------------------------------------------
struct ble_hs_cfg_stub ble_hs_cfg;

// ---- bond store ------------------------------------------------------------
#include "host/ble_store.h"
#include "store/config/ble_store_config.h"
int g_stub_store_write_calls = 0;
int g_stub_store_write_rc = 0;      // force a persist failure (what a full pool returns)
static int stub_store_write(int obj_type, const union ble_store_value *val) {
    (void)obj_type; (void)val;
    g_stub_store_write_calls++;
    return g_stub_store_write_rc;
}
int g_stub_store_read_rc = -1;                    // default: nothing stored yet
union ble_store_value g_stub_store_read_val;
static int stub_store_read(int obj_type, const union ble_store_key *key, union ble_store_value *val) {
    (void)obj_type; (void)key;
    if (g_stub_store_read_rc == 0) *val = g_stub_store_read_val;
    return g_stub_store_read_rc;
}

void ble_store_config_init(void) {
    ble_hs_cfg.store_write_cb = stub_store_write;
    ble_hs_cfg.store_read_cb  = stub_store_read;
}

int g_stub_delete_peer_calls = 0;
int ble_store_util_delete_peer(const ble_addr_t *peer_id_addr) {
    (void)peer_id_addr;
    g_stub_delete_peer_calls++;
    return 0;
}

int g_stub_unpair_oldest_calls = 0;
int ble_gap_unpair_oldest_peer(void) {
    g_stub_unpair_oldest_calls++;
    return 0;
}

int g_stub_bonded_peers = 0;
int ble_store_util_bonded_peers(ble_addr_t *out_peer_id_addrs, int *out_num_peers, int max_peers) {
    (void)out_peer_id_addrs; (void)max_peers;
    *out_num_peers = g_stub_bonded_peers;
    return 0;
}

// ---- mbuf helpers ----------------------------------------------------------
int g_stub_mbuf_alloc_fail = 0;

int ble_hs_mbuf_to_flat(struct os_mbuf *om, void *buf, uint16_t max, uint16_t *out_len) {
    if (!om) return -1;
    if (om->len > max) return -1;
    memcpy(buf, om->data, om->len);
    *out_len = om->len;
    return 0;
}

struct os_mbuf *ble_hs_mbuf_from_flat(const void *data, uint16_t len) {
    if (g_stub_mbuf_alloc_fail) return NULL;
    struct os_mbuf *om = calloc(1, sizeof *om);
    if (!om || len > STUB_MBUF_CAP) { free(om); return NULL; }
    memcpy(om->data, data, len);
    om->len = len;
    return om;
}

int g_stub_infer_auto_err = 0;       // fail infer_auto
int ble_hs_id_infer_auto(uint8_t priv, uint8_t *out_addr_type) {
    (void)priv;
    *out_addr_type = 0;   // public
    return g_stub_infer_auto_err;
}

int g_stub_resolve_enabled = -1;     // last enable passed to ble_hs_pvcy_set_resolve_enabled
int ble_hs_pvcy_set_resolve_enabled(int enable) {
    g_stub_resolve_enabled = enable;
    return 0;
}

// ---- ble_gatts -------------------------------------------------------------
const struct ble_gatt_svc_def *g_stub_registered_svcs = NULL;

int g_stub_notify_calls = 0;
uint16_t g_stub_last_notify_conn = 0;
uint16_t g_stub_last_notify_attr = 0;
uint8_t  g_stub_last_notify_data[256];
uint16_t g_stub_last_notify_len  = 0;

int g_stub_gatts_count_err = 0;
int g_stub_add_svcs_err    = 0;
int g_stub_notify_err      = 0;

int ble_gatts_count_cfg(const struct ble_gatt_svc_def *svcs) { (void)svcs; return g_stub_gatts_count_err; }

int ble_gatts_add_svcs(const struct ble_gatt_svc_def *svcs) {
    if (g_stub_add_svcs_err) return g_stub_add_svcs_err;
    g_stub_registered_svcs = svcs;
    // Walk svcs and assign val_handle so notify can find the right attr.
    uint16_t next = 1;
    for (size_t i = 0; svcs[i].characteristics != NULL; i++) {
        const struct ble_gatt_chr_def *chr = svcs[i].characteristics;
        for (size_t j = 0; chr[j].uuid != NULL; j++) {
            if (chr[j].val_handle) *chr[j].val_handle = next++;
        }
    }
    return 0;
}

int ble_gatts_notify_custom(uint16_t conn_handle, uint16_t attr_handle, struct os_mbuf *om) {
    g_stub_notify_calls++;
    g_stub_last_notify_conn = conn_handle;
    g_stub_last_notify_attr = attr_handle;
    g_stub_last_notify_len  = om->len;
    memcpy(g_stub_last_notify_data, om->data, om->len);
    free(om);
    return g_stub_notify_err;
}

// ---- ble_gap ---------------------------------------------------------------
int      g_stub_adv_active           = 0;
int      g_stub_adv_start_calls      = 0;
int      g_stub_terminate_calls      = 0;
uint16_t g_stub_last_terminate_handle = 0;
int      g_stub_update_params_calls  = 0;
ble_gap_event_fn g_stub_gap_event_cb = NULL;

int g_stub_adv_set_fields_err = 0;
int g_stub_adv_start_err      = 0;
int g_stub_update_params_err  = 0;

int     g_stub_adv_rsp_set_fields_calls = 0;
uint8_t g_stub_last_adv_mfg[8]          = {0};
uint8_t g_stub_last_adv_mfg_len         = 0;

int ble_gap_adv_active(void)                                       { return g_stub_adv_active; }
int ble_gap_adv_set_fields(const struct ble_hs_adv_fields *fields) {
    g_stub_last_adv_mfg_len = 0;
    if (fields && fields->mfg_data && fields->mfg_data_len <= sizeof g_stub_last_adv_mfg) {
        memcpy(g_stub_last_adv_mfg, fields->mfg_data, fields->mfg_data_len);
        g_stub_last_adv_mfg_len = fields->mfg_data_len;
    }
    return g_stub_adv_set_fields_err;
}
int ble_gap_adv_rsp_set_fields(const struct ble_hs_adv_fields *fields) {
    (void)fields;
    g_stub_adv_rsp_set_fields_calls++;
    return 0;
}
uint8_t g_stub_last_adv_own_addr = 0xFF;       // own_addr_type of the last successful adv_start
int ble_gap_adv_start(uint8_t own_addr_type, const void *direct_addr, int32_t duration_ms,
                       const struct ble_gap_adv_params *params,
                       ble_gap_event_fn cb, void *arg) {
    (void)direct_addr; (void)duration_ms; (void)params; (void)arg;
    if (g_stub_adv_start_err) return g_stub_adv_start_err;
    g_stub_adv_start_calls++;
    g_stub_last_adv_own_addr = own_addr_type;
    g_stub_adv_active = 1;
    g_stub_gap_event_cb = cb;
    return 0;
}
int ble_gap_terminate(uint16_t conn_handle, uint8_t reason) {
    (void)reason;
    g_stub_terminate_calls++;
    g_stub_last_terminate_handle = conn_handle;
    return 0;
}
int ble_gap_update_params(uint16_t conn_handle, const struct ble_gap_upd_params *p) {
    (void)conn_handle; (void)p;
    g_stub_update_params_calls++;
    return g_stub_update_params_err;
}
int g_stub_conn_bonded = 0;
int g_stub_conn_find_err = 0;   // non-zero → no live connection for the handle (a truly-failed connect)
int ble_gap_conn_find(uint16_t conn_handle, struct ble_gap_conn_desc *out_desc) {
    (void)conn_handle;
    if (g_stub_conn_find_err) return g_stub_conn_find_err;
    if (out_desc) {
        struct ble_gap_conn_desc d = {0};
        d.sec_state.bonded = (uint8_t)g_stub_conn_bonded;
        *out_desc = d;
    }
    return 0;
}

// ---- ble_svc_gap / ble_svc_gatt -------------------------------------------
int  g_stub_svc_gap_init_calls  = 0;
int  g_stub_svc_gatt_init_calls = 0;
char g_stub_svc_gap_device_name[64];

void ble_svc_gap_init(void)                            { g_stub_svc_gap_init_calls++; }
int  ble_svc_gap_device_name_set(const char *name) {
    strncpy(g_stub_svc_gap_device_name, name, sizeof g_stub_svc_gap_device_name - 1);
    return 0;
}
void ble_svc_gatt_init(void)                           { g_stub_svc_gatt_init_calls++; }

int      g_stub_svc_gatt_changed_calls = 0;
uint16_t g_stub_svc_gatt_changed_start = 0;
uint16_t g_stub_svc_gatt_changed_end   = 0;
void ble_svc_gatt_changed(uint16_t start_handle, uint16_t end_handle) {
    g_stub_svc_gatt_changed_calls++;
    g_stub_svc_gatt_changed_start = start_handle;
    g_stub_svc_gatt_changed_end   = end_handle;
}

// ---- nimble_port ----------------------------------------------------------
int g_stub_nimble_init_calls = 0;

esp_err_t g_stub_nimble_init_err = 0;
esp_err_t nimble_port_init(void) {
    g_stub_nimble_init_calls++;
    return g_stub_nimble_init_err;
}

// npl events run synchronously on put so a deferred initial push is observable inline in tests.
static struct ble_npl_eventq s_stub_dflt_eventq;
struct ble_npl_eventq *nimble_port_get_dflt_eventq(void) { return &s_stub_dflt_eventq; }
void ble_npl_event_init(struct ble_npl_event *ev, ble_npl_event_fn *fn, void *arg) {
    ev->fn = fn;
    ev->arg = arg;
}
void *ble_npl_event_get_arg(struct ble_npl_event *ev) { return ev->arg; }
void ble_npl_eventq_put(struct ble_npl_eventq *q, struct ble_npl_event *ev) {
    (void)q;
    if (ev->fn) ev->fn(ev);
}
void      nimble_port_run(void)                        {}
int       nimble_port_freertos_deinit(void)            { return 0; }
// Fire sync_cb so on_sync→start_advertising runs and captures the GAP event cb.
void nimble_port_freertos_init(nimble_host_task_t fn) {
    (void)fn;
    if (ble_hs_cfg.sync_cb) ble_hs_cfg.sync_cb();
}

// ---- esp_timer one-shot (pairing window); g_stub_esp_timer_us lives in stubs.c ----
#include "esp_timer.h"
esp_timer_cb_t g_stub_esp_timer_cb          = NULL;
void          *g_stub_esp_timer_arg         = NULL;
int            g_stub_esp_timer_start_calls  = 0;
int            g_stub_esp_timer_stop_calls   = 0;

esp_err_t esp_timer_create(const esp_timer_create_args_t *args, esp_timer_handle_t *out) {
    g_stub_esp_timer_cb  = args->callback;
    g_stub_esp_timer_arg = args->arg;
    *out = (esp_timer_handle_t)1;
    return 0;
}
esp_err_t esp_timer_start_once(esp_timer_handle_t h, uint64_t timeout_us) {
    (void)h; (void)timeout_us;
    g_stub_esp_timer_start_calls++;
    return 0;
}
esp_err_t esp_timer_stop(esp_timer_handle_t h) {
    (void)h;
    g_stub_esp_timer_stop_calls++;
    return 0;
}
