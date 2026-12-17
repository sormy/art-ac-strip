#include "wifi.h"

#include <stdio.h>
#include <string.h>

#include <esp_check.h>
#include <esp_event.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <freertos/FreeRTOS.h>
#include <mdns.h>
#include <nvs.h>
#include <sdkconfig.h>

#include "captive_dns.h"
#include "device_id.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "ports_sm.h"
#include "timer_util.h"

#define NVS_NAMESPACE      "wifi"
#define NVS_KEY_SAVED      "saved"
#define AP_MAX_CLIENTS     4
#define APPLY_DELAY_MS     500   // lets an HTTP reply leave before the network under it changes
#define MDNS_SERVICE       "_art-ac-strip"
#define MDNS_PROTO         "_tcp"
#define MDNS_TXT_NAME      "name"

#if CONFIG_APP_WIFI_AUTO_SETUP
#define AUTO_SETUP true
#else
#define AUTO_SETUP false
#endif

static const char *TAG = "wifi";

typedef struct {
    char ssid[WIFI_SSID_MAX + 1];
    char psk[WIFI_PSK_MAX + 1];
} creds_t;

typedef struct {
    uint8_t mode;   // wifi_sm_mode_t
    creds_t creds;
} saved_t;

static portMUX_TYPE       s_mux = portMUX_INITIALIZER_UNLOCKED;   // guards everything below but the handles
static wifi_sm_t          s_sm;
static saved_t            s_saved;
static creds_t            s_trial;
static uint32_t           s_ip;
static uint8_t            s_clients;
static wifi_sm_actions_t  s_deferred;
static bool               s_has_deferred;
static esp_timer_handle_t s_retry_timer;
static esp_timer_handle_t s_apply_timer;
static char               s_device_id[DEVICE_ID_LEN];

static bool load_saved(saved_t *out) {
    nvs_handle_t h;
    if (nvs_open(NVS_NAMESPACE, NVS_READONLY, &h) != ESP_OK) return false;
    size_t len = sizeof *out;
    esp_err_t err = nvs_get_blob(h, NVS_KEY_SAVED, out, &len);
    nvs_close(h);
    return err == ESP_OK && len == sizeof *out && out->mode <= WIFI_SM_MODE_AP;
}

static esp_err_t store_saved(const saved_t *saved) {
    nvs_handle_t h;
    ESP_RETURN_ON_ERROR(nvs_open(NVS_NAMESPACE, NVS_READWRITE, &h), TAG, "nvs_open");
    esp_err_t err = nvs_set_blob(h, NVS_KEY_SAVED, saved, sizeof *saved);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

static esp_err_t erase_saved(void) {
    nvs_handle_t h;
    ESP_RETURN_ON_ERROR(nvs_open(NVS_NAMESPACE, NVS_READWRITE, &h), TAG, "nvs_open");
    esp_err_t err = nvs_erase_all(h);
    if (err == ESP_OK) err = nvs_commit(h);
    nvs_close(h);
    return err;
}

static void publish_link(void) {
    portENTER_CRITICAL(&s_mux);
    bool up = s_ip != 0 || s_clients > 0;
    portEXIT_CRITICAL(&s_mux);
    led_set_connected(LED_LINK_WIFI, up);
}

static void set_ap(wifi_sm_ap_t which) {
    portENTER_CRITICAL(&s_mux);
    creds_t creds = which == WIFI_SM_AP_SAVED ? s_saved.creds : (creds_t){0};
    s_clients = 0;
    portEXIT_CRITICAL(&s_mux);
    publish_link();
    if (which != WIFI_SM_AP_SETUP) captive_dns_stop();
    if (which == WIFI_SM_AP_OFF) {
        esp_err_t err = esp_wifi_set_mode(WIFI_MODE_STA);
        if (err != ESP_OK) ESP_LOGE(TAG, "AP down failed err=%d", err);
        else ESP_LOGI(TAG, "AP down");
        return;
    }
    if (which == WIFI_SM_AP_SETUP) {   // public by design: anyone who reads the name can decrypt it
        memcpy(creds.ssid, s_device_id, strlen(s_device_id));
        memcpy(creds.psk, s_device_id, strlen(s_device_id));
    } else if (creds.ssid[0] == '\0') {
        memcpy(creds.ssid, s_device_id, strlen(s_device_id));
    }
    wifi_config_t cfg = {0};
    size_t n = strlen(creds.ssid);
    memcpy(cfg.ap.ssid, creds.ssid, n);
    cfg.ap.ssid_len = (uint8_t)n;
    memcpy(cfg.ap.password, creds.psk, strlen(creds.psk));
    cfg.ap.authmode = creds.psk[0] ? WIFI_AUTH_WPA2_WPA3_PSK : WIFI_AUTH_OPEN;
    cfg.ap.max_connection = AP_MAX_CLIENTS;
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_APSTA);
    if (err == ESP_OK) err = esp_wifi_set_config(WIFI_IF_AP, &cfg);
    if (err != ESP_OK) ESP_LOGE(TAG, "AP up ssid=%s failed err=%d", creds.ssid, err);
    else ESP_LOGI(TAG, "AP up ssid=%s %s%s", creds.ssid, creds.psk[0] ? "wpa2/wpa3" : "open",
                  which == WIFI_SM_AP_SETUP ? " (setup)" : "");
    if (err == ESP_OK && which == WIFI_SM_AP_SETUP && (err = captive_dns_start(WIFI_AP_IP)) != ESP_OK)
        ESP_LOGE(TAG, "setup page unreachable by name: dns err=%d", err);
}

static void join_network(const creds_t *c) {
    wifi_config_t cfg = {0};
    memcpy(cfg.sta.ssid, c->ssid, strlen(c->ssid));
    memcpy(cfg.sta.password, c->psk, strlen(c->psk));
    cfg.sta.threshold.authmode = c->psk[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &cfg);
    if (err == ESP_OK) err = esp_wifi_connect();
    if (err != ESP_OK) ESP_LOGE(TAG, "connect ssid=%s failed err=%d", c->ssid, err);
    else ESP_LOGI(TAG, "joining ssid=%s", c->ssid);
}

static void run(wifi_sm_actions_t a);

static void save_trial(void) {
    portENTER_CRITICAL(&s_mux);
    saved_t saved = { .mode = WIFI_SM_MODE_STATION, .creds = s_trial };
    portEXIT_CRITICAL(&s_mux);
    esp_err_t err = store_saved(&saved);
    if (err == ESP_OK) {
        portENTER_CRITICAL(&s_mux);
        s_saved = saved;
        portEXIT_CRITICAL(&s_mux);
        ESP_LOGI(TAG, "saved station ssid=%s", saved.creds.ssid);
        return;
    }
    ESP_LOGE(TAG, "save ssid=%s failed err=%d", saved.creds.ssid, err);
    portENTER_CRITICAL(&s_mux);
    wifi_sm_actions_t rollback = wifi_sm_save_failed(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    run(rollback);
}

// Carries out what wifi_sm decided. Never called under s_mux: every step reaches into the Wi-Fi stack.
static void run(wifi_sm_actions_t a) {
    if (a.disconnect) esp_wifi_disconnect();
    if (a.set_ap) set_ap(a.ap);
    if (a.erase_saved) {
        esp_err_t err = erase_saved();
        if (err != ESP_OK) ESP_LOGE(TAG, "erase failed err=%d", err);
        portENTER_CRITICAL(&s_mux);
        memset(&s_saved, 0, sizeof s_saved);
        portEXIT_CRITICAL(&s_mux);
    }
    if (a.save_trial) save_trial();
    if (a.connect != WIFI_SM_CREDS_NONE) {
        portENTER_CRITICAL(&s_mux);
        creds_t c = a.connect == WIFI_SM_CREDS_TRIAL ? s_trial : s_saved.creds;
        portEXIT_CRITICAL(&s_mux);
        join_network(&c);
    }
    if (a.retry_in_ms) {
        esp_timer_stop(s_retry_timer);
        esp_err_t err = timer_start_once_ms(s_retry_timer, a.retry_in_ms);
        if (err == ESP_OK) ESP_LOGI(TAG, "retry in %lums", (unsigned long)a.retry_in_ms);
        else ESP_LOGE(TAG, "retry timer start failed err=%d", err);
    }
    if (a.close_window) pairing_close("wifi changed");   // last: its observer re-enters wifi_sm
}

static void run_deferred(void *arg) {
    (void)arg;
    portENTER_CRITICAL(&s_mux);
    wifi_sm_actions_t a = s_deferred;
    bool due = s_has_deferred;
    s_has_deferred = false;
    portEXIT_CRITICAL(&s_mux);
    if (due) run(a);
}

static void flush_deferred(void) {   // before any change, so queued actions see the state they were made for
    esp_timer_stop(s_apply_timer);
    run_deferred(NULL);
}

static void defer(wifi_sm_actions_t a) {
    portENTER_CRITICAL(&s_mux);
    s_deferred = a;
    s_has_deferred = true;
    portEXIT_CRITICAL(&s_mux);
    esp_err_t err = timer_start_once_ms(s_apply_timer, APPLY_DELAY_MS);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) ESP_LOGE(TAG, "apply timer start failed err=%d", err);   // INVALID_STATE: already pending
}

static wifi_sm_error_t drop_reason(uint8_t reason) {
    switch (reason) {
    case WIFI_REASON_ASSOC_LEAVE:
        return WIFI_SM_ERR_NONE;   // we asked to leave
    case WIFI_REASON_AUTH_FAIL:
    case WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT:
    case WIFI_REASON_HANDSHAKE_TIMEOUT:
        return WIFI_SM_ERR_AUTH;
    case WIFI_REASON_NO_AP_FOUND:
        return WIFI_SM_ERR_NO_AP;
    default:
        return WIFI_SM_ERR_OTHER;
    }
}

static void count_client(int delta) {
    portENTER_CRITICAL(&s_mux);
    if (delta > 0 || s_clients > 0) s_clients = (uint8_t)(s_clients + delta);
    portEXIT_CRITICAL(&s_mux);
    publish_link();
}

static void on_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    (void)arg;
    wifi_sm_actions_t a;
    if (base == WIFI_EVENT && id == WIFI_EVENT_AP_STACONNECTED) {
        count_client(1);
        return;
    }
    if (base == WIFI_EVENT && id == WIFI_EVENT_AP_STADISCONNECTED) {
        count_client(-1);
        return;
    }
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        const wifi_event_sta_disconnected_t *e = data;
        wifi_sm_error_t why = drop_reason(e->reason);
        if (why != WIFI_SM_ERR_NONE) ESP_LOGW(TAG, "disconnected reason=%u", e->reason);
        portENTER_CRITICAL(&s_mux);
        s_ip = 0;
        a = wifi_sm_disconnected(&s_sm, why);
        portEXIT_CRITICAL(&s_mux);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        const ip_event_got_ip_t *e = data;
        ESP_LOGI(TAG, "connected ip=" IPSTR, IP2STR(&e->ip_info.ip));
        portENTER_CRITICAL(&s_mux);
        s_ip = e->ip_info.ip.addr;
        a = wifi_sm_got_ip(&s_sm);
        portEXIT_CRITICAL(&s_mux);
    } else {
        return;
    }
    publish_link();
    run(a);
}

static void on_window(bool open) {
    portENTER_CRITICAL(&s_mux);
    wifi_sm_actions_t a = wifi_sm_window(&s_sm, open);
    portEXIT_CRITICAL(&s_mux);
    run(a);
}

static void on_retry(void *arg) {
    (void)arg;
    portENTER_CRITICAL(&s_mux);
    wifi_sm_actions_t a = wifi_sm_retry_due(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    run(a);
}

#define TXT_U8_MAX sizeof "255"   // a TXT number: up to 3 digits + NUL

static esp_err_t start_mdns(void) {
    char ports[TXT_U8_MAX];
    char version[TXT_U8_MAX];
    snprintf(ports, sizeof ports, "%u", (unsigned)PORTS_COUNT);
    snprintf(version, sizeof version, "%u", (unsigned)WIFI_API_VERSION);
    mdns_txt_item_t txt[] = {
        { "v", version },
        { "n", ports },
        { "sec", WIFI_SECURITY },
        { "fw", ota_version() },
    };
    ESP_RETURN_ON_ERROR(mdns_init(), TAG, "mdns_init");
    ESP_RETURN_ON_ERROR(mdns_hostname_set(s_device_id), TAG, "mdns hostname");
    ESP_RETURN_ON_ERROR(mdns_instance_name_set(s_device_id), TAG, "mdns instance");
    return mdns_service_add(s_device_id, MDNS_SERVICE, MDNS_PROTO, WIFI_HTTP_PORT, txt,
                            sizeof txt / sizeof txt[0]);
}

esp_err_t wifi_set_name(const char *name) {
    return *name ? mdns_service_txt_item_set(MDNS_SERVICE, MDNS_PROTO, MDNS_TXT_NAME, name)
                 : mdns_service_txt_item_remove(MDNS_SERVICE, MDNS_PROTO, MDNS_TXT_NAME);
}

esp_err_t wifi_init(const char *device_id) {
    strncpy(s_device_id, device_id, sizeof s_device_id - 1);
    s_device_id[sizeof s_device_id - 1] = '\0';
    s_ip = 0;
    s_clients = 0;
    s_has_deferred = false;
    memset(&s_trial, 0, sizeof s_trial);
    if (!load_saved(&s_saved)) memset(&s_saved, 0, sizeof s_saved);

    ESP_RETURN_ON_ERROR(esp_netif_init(), TAG, "netif");
    esp_err_t err = esp_event_loop_create_default();
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) return err;   // INVALID_STATE: already running
    esp_netif_t *sta = esp_netif_create_default_wifi_sta();
    esp_netif_create_default_wifi_ap();
    ESP_RETURN_ON_ERROR(esp_netif_set_hostname(sta, s_device_id), TAG, "hostname");

    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_RETURN_ON_ERROR(esp_wifi_init(&cfg), TAG, "wifi_init");
    ESP_RETURN_ON_ERROR(esp_wifi_set_storage(WIFI_STORAGE_RAM), TAG, "storage");   // we save, after a join
    const int32_t wifi_events[] = { WIFI_EVENT_STA_DISCONNECTED, WIFI_EVENT_AP_STACONNECTED,
                                    WIFI_EVENT_AP_STADISCONNECTED };
    for (size_t i = 0; i < sizeof wifi_events / sizeof wifi_events[0]; i++)
        ESP_RETURN_ON_ERROR(esp_event_handler_register(WIFI_EVENT, wifi_events[i], on_event, NULL), TAG, "handler");
    ESP_RETURN_ON_ERROR(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, on_event, NULL), TAG, "handler");
    ESP_RETURN_ON_ERROR(esp_wifi_set_mode(WIFI_MODE_STA), TAG, "mode");
    ESP_RETURN_ON_ERROR(esp_wifi_start(), TAG, "start");

    ESP_RETURN_ON_ERROR(timer_create_named(on_retry, "wifi_retry", &s_retry_timer), TAG, "retry timer");
    ESP_RETURN_ON_ERROR(timer_create_named(run_deferred, "wifi_apply", &s_apply_timer), TAG, "apply timer");
    ESP_RETURN_ON_ERROR(start_mdns(), TAG, "mdns");
    if (!pairing_add_observer(on_window)) return ESP_ERR_NO_MEM;

    portENTER_CRITICAL(&s_mux);
    wifi_sm_actions_t a = wifi_sm_start(&s_sm, (wifi_sm_mode_t)s_saved.mode, AUTO_SETUP);
    portEXIT_CRITICAL(&s_mux);
    ESP_LOGI(TAG, "init mode=%s ssid=%s", wifi_sm_mode_name(s_sm.mode), s_saved.creds.ssid);
    run(a);
    return ESP_OK;
}

void wifi_get_status(wifi_status_t *out) {
    memset(out, 0, sizeof *out);
    portENTER_CRITICAL(&s_mux);
    out->mode = s_sm.mode;
    out->state = s_sm.state;
    out->last_error = s_sm.last_error;
    out->setup = s_sm.ap == WIFI_SM_AP_SETUP;
    out->clients = s_clients;
    out->ip = s_ip;
    const char *ssid = s_sm.trial ? s_trial.ssid : s_saved.creds.ssid;
    if (s_sm.mode == WIFI_SM_MODE_AP && !s_sm.trial && ssid[0] == '\0') ssid = s_device_id;
    strncpy(out->ssid, ssid, WIFI_SSID_MAX);
    portEXIT_CRITICAL(&s_mux);
    if (out->state == WIFI_SM_SERVING) out->ip = esp_ip4addr_aton(WIFI_AP_IP);
    wifi_ap_record_t ap;
    if (out->state == WIFI_SM_CONNECTED && esp_wifi_sta_get_ap_info(&ap) == ESP_OK) out->rssi = ap.rssi;
}

bool wifi_is_setup_address(uint32_t local_ip) {
    portENTER_CRITICAL(&s_mux);
    bool setup = s_sm.ap == WIFI_SM_AP_SETUP;
    portEXIT_CRITICAL(&s_mux);
    return setup && (local_ip == WIFI_ADDR_UNKNOWN || local_ip == esp_ip4addr_aton(WIFI_AP_IP));
}

static bool psk_valid(size_t len) { return len == 0 || (len >= WIFI_PSK_MIN && len <= WIFI_PSK_MAX); }

bool wifi_creds_valid(const char *ssid, const char *psk, bool station) {
    size_t n = strlen(ssid);
    return (n > 0 || !station) && n <= WIFI_SSID_MAX && psk_valid(strlen(psk));
}

static creds_t make_creds(const char *ssid, const char *psk) {
    creds_t c = {0};
    memcpy(c.ssid, ssid, strlen(ssid));
    memcpy(c.psk, psk, strlen(psk));
    return c;
}

bool wifi_in_range(const char *ssid) {
    wifi_scan_config_t scan = { .ssid = (uint8_t *)ssid };
    esp_err_t err = esp_wifi_scan_start(&scan, true);
    if (err != ESP_OK) {   // a scan fails while the station is mid-connect: let the join report it
        ESP_LOGW(TAG, "scan failed err=%d; ssid=%s unchecked", err, ssid);
        return true;
    }
    uint16_t found = 0;
    err = esp_wifi_scan_get_ap_num(&found);
    esp_wifi_clear_ap_list();
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "scan count failed err=%d; ssid=%s unchecked", err, ssid);
        return true;
    }
    if (found == 0) ESP_LOGW(TAG, "ssid=%s not in range", ssid);
    return found > 0;
}

wifi_result_t wifi_join(const char *ssid, const char *psk) {
    if (!wifi_creds_valid(ssid, psk, true)) return WIFI_ERR_BAD_ARG;
    flush_deferred();
    creds_t trial = make_creds(ssid, psk);
    portENTER_CRITICAL(&s_mux);
    s_trial = trial;
    wifi_sm_actions_t a = wifi_sm_join(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    defer(a);
    return WIFI_OK;
}

wifi_result_t wifi_set_ap(const char *ssid, const char *psk) {
    if (!wifi_creds_valid(ssid, psk, false)) return WIFI_ERR_BAD_ARG;
    flush_deferred();
    saved_t saved = { .mode = WIFI_SM_MODE_AP, .creds = make_creds(ssid, psk) };
    esp_err_t err = store_saved(&saved);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "save AP failed err=%d", err);
        return WIFI_ERR_STORAGE;
    }
    portENTER_CRITICAL(&s_mux);
    s_saved = saved;
    wifi_sm_actions_t a = wifi_sm_ap_saved(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    ESP_LOGI(TAG, "saved AP ssid=%s", ssid[0] ? ssid : s_device_id);
    defer(a);
    return WIFI_OK;
}

wifi_result_t wifi_forget(void) {
    flush_deferred();
    esp_err_t err = erase_saved();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "forget failed err=%d", err);
        return WIFI_ERR_STORAGE;
    }
    portENTER_CRITICAL(&s_mux);
    memset(&s_saved, 0, sizeof s_saved);
    wifi_sm_actions_t a = wifi_sm_forget(&s_sm);
    portEXIT_CRITICAL(&s_mux);
    ESP_LOGI(TAG, "forgot saved settings");
    defer(a);
    return WIFI_OK;
}
