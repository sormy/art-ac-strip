#include "rest.h"

#include <string.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <esp_check.h>
#include <esp_http_server.h>
#include <esp_log.h>
#include <esp_system.h>
#include <esp_timer.h>

#include "api.h"
#include "auth.h"
#include "bytes.h"
#include "debug.h"
#include "device_id.h"
#include "led.h"
#include "ota.h"
#include "pairing.h"
#include "ports_sm.h"
#include "rest_auth.h"
#include "rest_json.h"
#include "rest_sse.h"
#include "timer_util.h"
#include "wifi.h"

#if CONFIG_APP_WIFI_AUTH_HMAC
#define WIFI_SIGNED true
#else
#define WIFI_SIGNED false
#endif

#define RESP_MAX         REST_JSON_MAX
#define STACK_BASE       4096   // httpd's default
// Handlers keep a body, a response, and a signature on the stack; verifying copies the body once more.
#define STACK_SIZE       (STACK_BASE + 2 * REST_BODY_MAX + RESP_MAX + REST_AUTH_PREFIX_MAX + sizeof(rest_auth_t))
#define PORT_PREFIX      "/v1/ports/"
#define TOGGLE_SUFFIX    "/toggle"
#define PORT_DIGITS_MAX  3
#define DECIMAL_BASE     10
#define V4_MAPPED_LEN    12   // ::ffff:a.b.c.d — how an IPv6 socket sees an IPv4 peer
#define OTA_CHUNK        1024
#define OTA_STALL_RETRIES 6     // × httpd's 5 s recv timeout: rides out a Wi-Fi stall, still drops a dead client
#define REBOOT_DELAY_MS  500    // lets the reply leave first
#define STAGED_JSON      "{\"staged\":true}"
#define REBOOTING_JSON   "{\"rebooting\":true}"
#define MAX_URI_HANDLERS 20
#define SETUP_PAGE_URL   "http://" WIFI_AP_IP "/"
#define HTML_TYPE        "text/html"
#define ENROLLED_JSON    "{\"enrolled\":true}"
#define JSON_TYPE        "application/json"

#define HTTP_200 "200 OK"
#define HTTP_202 "202 Accepted"
#define HTTP_302 "302 Found"
#define HTTP_400 "400 Bad Request"
#define HTTP_401 "401 Unauthorized"
#define HTTP_403 "403 Forbidden"
#define HTTP_404 "404 Not Found"
#define HTTP_409 "409 Conflict"
#define HTTP_413 "413 Payload Too Large"
#define HTTP_500 "500 Internal Server Error"
#define HTTP_503 "503 Service Unavailable"

#define ERR_BAD_REQUEST    "bad_request"
#define ERR_NO_SUCH_PORT   "no_such_port"
#define ERR_HARDWARE       "hardware_failed"
#define ERR_SETUP_NETWORK  "setup_network"
#define ERR_TOO_MANY       "too_many_streams"
#define ERR_OTA_BUSY       "ota_busy"
#define ERR_BAD_IMAGE      "bad_image"
#define ERR_NO_SLOT        "no_ota_slot"
#define ERR_FLASH          "flash_failed"
#define ERR_SSID_NOT_FOUND "ssid_not_found"
#define ERR_TOO_LARGE      "too_large"
#define ERR_STORAGE        "storage_failed"
#define ERR_BAD_SIGNATURE  "bad_signature"
#define ERR_STALE_COUNTER  "stale_counter"
#define ERR_WINDOW_CLOSED  "window_closed"
#define ERR_TABLE_FULL     "table_full"
#define ERR_INTERNAL       "{\"error\":\"internal\",\"detail\":null}"
#define WIFI_CREDS_DETAIL  "ssid up to 32 B, psk empty or 8-63 B"
#define NAME_DETAIL        "expected {\"name\":null|\"1-32 B of UTF-8, no control or format characters\"}"
#define ERR_PENDING        "action_pending"

static const char *TAG = "rest";

static char               s_device_id[DEVICE_ID_LEN];
static esp_timer_handle_t s_reboot_timer;
static const char         OTA_OWNER = 0;   // only its address matters: the LAN's token for ota sessions
static bool               s_window_has_secret;   // the secret this window admitted, which may be resent
static uint8_t            s_window_secret[AUTH_SECRET_LEN];

static esp_err_t send_json(httpd_req_t *r, const char *status, const char *json) {
    httpd_resp_set_status(r, status);
    httpd_resp_set_type(r, JSON_TYPE);
    return httpd_resp_send(r, json, (ssize_t)strlen(json));
}

static esp_err_t send_encoded(httpd_req_t *r, const char *status, bool encoded, const char *json) {
    if (encoded) return send_json(r, status, json);
    ESP_LOGE(TAG, "%s: response exceeds %d B", r->uri, RESP_MAX);
    return send_json(r, HTTP_500, ERR_INTERNAL);
}

static esp_err_t send_error(httpd_req_t *r, const char *status, const char *code, const char *detail) {
    char json[RESP_MAX];
    ESP_LOGW(TAG, "%s rejected: %s", r->uri, code);
    return send_encoded(r, status, rest_json_error(code, detail, json, sizeof json), json);
}

static esp_err_t send_wifi_status(httpd_req_t *r, const char *status) {
    wifi_status_t st;
    wifi_get_status(&st);
    char json[RESP_MAX];
    return send_encoded(r, status, rest_json_wifi_status(&st, pairing_is_open(), json, sizeof json), json);
}

// The whole body into buf (nul-terminated). false after replying, so the handler just returns.
static bool read_body(httpd_req_t *r, char *buf, size_t cap, esp_err_t *reply) {
    if (r->content_len >= cap) {
        *reply = send_error(r, HTTP_413, ERR_TOO_LARGE, NULL);
        return false;
    }
    size_t got = 0;
    while (got < r->content_len) {
        int n = httpd_req_recv(r, buf + got, r->content_len - got);
        if (n <= 0) {
            ESP_LOGW(TAG, "%s: body recv failed n=%d", r->uri, n);
            *reply = ESP_FAIL;   // the server drops the connection
            return false;
        }
        got += (size_t)n;
    }
    buf[got] = '\0';
    return true;
}

static const char *method_name(httpd_req_t *r) {
    switch (r->method) {
    case HTTP_PUT:    return "PUT";
    case HTTP_POST:   return "POST";
    case HTTP_DELETE: return "DELETE";
    default:          return NULL;
    }
}

// The signature headers of a write. false after replying.
static bool signature_of(httpd_req_t *r, rest_auth_t *a, esp_err_t *reply) {
    char counter[REST_AUTH_COUNTER_DIGITS + 1];
    char signature[2 * AUTH_TAG_LEN + 1];
    bool ok = httpd_req_get_hdr_value_str(r, REST_AUTH_COUNTER_HEADER, counter, sizeof counter) == ESP_OK
              && httpd_req_get_hdr_value_str(r, REST_AUTH_SIGNATURE_HEADER, signature, sizeof signature) == ESP_OK
              && rest_auth_parse(method_name(r), r->uri, counter, signature, a);
    if (!ok)
        *reply = send_error(r, HTTP_401, ERR_BAD_SIGNATURE,
                            "writes need " REST_AUTH_COUNTER_HEADER " and " REST_AUTH_SIGNATURE_HEADER);
    return ok;
}

// false after replying.
static bool accepted(httpd_req_t *r, auth_result_t result, esp_err_t *reply) {
    switch (result) {
    case AUTH_OK:
        return true;
    case AUTH_REPLAY:
        *reply = send_error(r, HTTP_409, ERR_STALE_COUNTER, "sign with a counter above /v1/auth/counter");
        return false;
    case AUTH_STORAGE:
        *reply = send_error(r, HTTP_500, ERR_STORAGE, NULL);
        return false;
    default:
        *reply = send_error(r, HTTP_401, ERR_BAD_SIGNATURE, NULL);
        return false;
    }
}

// A write's body, checked against its signature when the LAN signs, unless `window_grants` and the
// button window is open. false after replying.
static bool read_write(httpd_req_t *r, char *body, size_t cap, bool window_grants, esp_err_t *reply) {
    bool check = WIFI_SIGNED && !(window_grants && pairing_is_open());
    rest_auth_t a;
    if (check && !signature_of(r, &a, reply)) return false;
    if (!read_body(r, body, cap, reply)) return false;
    return !check || accepted(r, rest_auth_verify(&a, (const uint8_t *)body, r->content_len), reply);
}

static void on_window(bool open) {
    if (open) s_window_has_secret = false;
}

// Enrolls a client secret: the button window admits one (resending it is a no-op). false after replying.
static bool enrolled(httpd_req_t *r, const uint8_t secret[AUTH_SECRET_LEN], esp_err_t *reply) {
    if (!pairing_is_open()) {
        *reply = send_error(r, HTTP_403, ERR_WINDOW_CLOSED, "hold the button to open it");
        return false;
    }
    bool resend = s_window_has_secret && bytes_equal_ct(secret, s_window_secret, AUTH_SECRET_LEN);
    if (!resend && !pairing_claim()) {
        *reply = send_error(r, HTTP_403, ERR_WINDOW_CLOSED, "this window admitted a credential already");
        return false;
    }
    esp_err_t err = auth_enroll(secret);
    if (err != ESP_OK && !resend) pairing_unclaim();
    if (err == ESP_OK) {
        s_window_has_secret = true;
        memcpy(s_window_secret, secret, AUTH_SECRET_LEN);
        return true;
    }
    *reply = err == ESP_ERR_NO_MEM ? send_error(r, HTTP_409, ERR_TABLE_FULL, NULL)
                                   : send_error(r, HTTP_500, ERR_STORAGE, NULL);
    return false;
}

static esp_err_t get_info(httpd_req_t *r) {
    char name[API_NAME_MAX + 1];
    api_name_get(name);
    rest_info_t info = { .id = s_device_id, .name = name[0] ? name : NULL, .firmware = ota_version(),
                         .ports = PORTS_COUNT };
    char json[RESP_MAX];
    return send_encoded(r, HTTP_200, rest_json_info(&info, json, sizeof json), json);
}

static esp_err_t get_wifi(httpd_req_t *r) { return send_wifi_status(r, HTTP_200); }

static esp_err_t send_wifi_result(httpd_req_t *r, wifi_result_t result, const char *ok_status) {
    switch (result) {
    case WIFI_OK:            return send_wifi_status(r, ok_status);
    case WIFI_ERR_BAD_ARG:   return send_error(r, HTTP_400, ERR_BAD_REQUEST, WIFI_CREDS_DETAIL);
    default:                 return send_error(r, HTTP_500, ERR_STORAGE, NULL);
    }
}

static esp_err_t put_wifi(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (!read_write(r, body, sizeof body, true, &reply)) return reply;
    rest_wifi_put_t put;
    if (!rest_json_wifi_put(body, r->content_len, &put))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, "expected {\"mode\":\"station\"|\"ap\",\"ssid\",\"psk\"}");
    bool station = put.mode != WIFI_SM_MODE_AP;
    if (!wifi_creds_valid(put.ssid, put.psk, station)) return send_error(r, HTTP_400, ERR_BAD_REQUEST, WIFI_CREDS_DETAIL);
    if (WIFI_SIGNED && put.has_secret && !enrolled(r, put.secret, &reply)) return reply;   // before the change closes the window
    if (!station) return send_wifi_result(r, wifi_set_ap(put.ssid, put.psk), HTTP_200);
    if (!wifi_in_range(put.ssid)) return send_error(r, HTTP_404, ERR_SSID_NOT_FOUND, NULL);
    return send_wifi_result(r, wifi_join(put.ssid, put.psk), HTTP_202);   // the join runs on after the reply
}

static esp_err_t delete_wifi(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (!read_write(r, body, sizeof body, true, &reply)) return reply;
    return send_wifi_result(r, wifi_forget(), HTTP_200);
}

static esp_err_t send_ports(httpd_req_t *r) {
    port_mask_t mask = api_ports_get();
    char json[RESP_MAX];
    return send_encoded(r, HTTP_200, rest_json_ports(&mask, json, sizeof json), json);
}

static esp_err_t send_policy(httpd_req_t *r) {
    port_power_on_policy_t ports[PORTS_COUNT], system;
    api_policy_get(ports, &system);
    char json[RESP_MAX];
    return send_encoded(r, HTTP_200, rest_json_policy(ports, system, json, sizeof json), json);
}

static esp_err_t send_api_result(httpd_req_t *r, api_err_t err, esp_err_t (*send_ok)(httpd_req_t *)) {
    switch (err) {
    case API_OK:           return send_ok(r);
    case API_ERR_BAD_ARG:  return send_error(r, HTTP_400, ERR_BAD_REQUEST, NULL);
    case API_ERR_HARDWARE: return send_error(r, HTTP_500, ERR_HARDWARE, NULL);
    default:               return send_error(r, HTTP_500, ERR_STORAGE, NULL);
    }
}

// The outlet in "/v1/ports/<n><suffix>": false unless n is a decimal index below PORTS_COUNT and the
// rest is exactly `suffix`.
static bool parse_port(const char *uri, const char *suffix, uint8_t *port) {
    const char *digits = uri + strlen(PORT_PREFIX);
    const char *p = digits;
    unsigned n = 0;
    while (*p >= '0' && *p <= '9' && p - digits < PORT_DIGITS_MAX) n = n * DECIMAL_BASE + (unsigned)(*p++ - '0');
    if (p == digits || n >= PORTS_COUNT || strcmp(p, suffix) != 0) return false;
    *port = (uint8_t)n;
    return true;
}

static const uint8_t V4_MAPPED[V4_MAPPED_LEN] = { [V4_MAPPED_LEN - 2] = 0xff, [V4_MAPPED_LEN - 1] = 0xff };   // ::ffff:

// The strip's IPv4 address this request came in on, or WIFI_ADDR_UNKNOWN.
static uint32_t local_ipv4(httpd_req_t *r) {
    struct sockaddr_storage addr;
    socklen_t len = sizeof addr;
    if (getsockname(httpd_req_to_sockfd(r), (struct sockaddr *)&addr, &len) != 0) return WIFI_ADDR_UNKNOWN;
    if (addr.ss_family == AF_INET) return ((const struct sockaddr_in *)&addr)->sin_addr.s_addr;
    const struct sockaddr_in6 *v6 = (const struct sockaddr_in6 *)&addr;
    if (addr.ss_family != AF_INET6 || memcmp(v6->sin6_addr.s6_addr, V4_MAPPED, V4_MAPPED_LEN) != 0)
        return WIFI_ADDR_UNKNOWN;
    uint32_t ip;
    memcpy(&ip, &v6->sin6_addr.s6_addr[V4_MAPPED_LEN], sizeof ip);
    return ip;
}

// The setup network's password is no secret, so control routes refuse it. true after replying.
static bool refused_on_setup(httpd_req_t *r, esp_err_t *reply) {
    if (!wifi_is_setup_address(local_ipv4(r))) return false;
    *reply = send_error(r, HTTP_403, ERR_SETUP_NETWORK, "control is off on the setup network");
    return true;
}

extern const char SETUP_PAGE[] asm("_binary_setup_html_start");   // nul-terminated by EMBED_TXTFILES

static esp_err_t get_setup_page(httpd_req_t *r) {
    if (!wifi_is_setup_address(local_ipv4(r))) return httpd_resp_send_err(r, HTTPD_404_NOT_FOUND, NULL);
    httpd_resp_set_type(r, HTML_TYPE);
    return httpd_resp_send(r, SETUP_PAGE, HTTPD_RESP_USE_STRLEN);
}

// A phone's captive-portal probe lands here: sending it to the setup page makes the phone open it.
static esp_err_t not_found(httpd_req_t *r, httpd_err_code_t err) {
    if (!wifi_is_setup_address(local_ipv4(r))) return httpd_resp_send_err(r, err, NULL);
    httpd_resp_set_status(r, HTTP_302);
    httpd_resp_set_hdr(r, "Location", SETUP_PAGE_URL);
    return httpd_resp_send(r, NULL, 0);
}

static esp_err_t get_ports(httpd_req_t *r) {
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    return send_ports(r);
}

static esp_err_t put_ports(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    port_mask_t mask;
    if (!rest_json_ports_put(body, r->content_len, &mask))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, "expected {\"on\":[bool × ports]}");
    return send_api_result(r, api_ports_apply(mask), send_ports);
}

static esp_err_t put_port(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    uint8_t port;
    if (!parse_port(r->uri, "", &port)) return send_error(r, HTTP_404, ERR_NO_SUCH_PORT, NULL);
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    bool on;
    if (!rest_json_port_put(body, r->content_len, &on))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, "expected {\"on\":bool}");
    return send_api_result(r, api_port_set(port, on), send_ports);
}

static esp_err_t post_port(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    uint8_t port;
    if (!parse_port(r->uri, TOGGLE_SUFFIX, &port)) return send_error(r, HTTP_404, ERR_NO_SUCH_PORT, NULL);
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    return send_api_result(r, api_port_toggle(port), send_ports);
}

static esp_err_t get_policy(httpd_req_t *r) {
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    return send_policy(r);
}

static esp_err_t put_policy(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    port_power_on_policy_t ports[PORTS_COUNT], system;
    if (!rest_json_policy_put(body, r->content_len, ports, &system))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, "expected {\"system\":policy,\"ports\":[policy × ports]}");
    return send_api_result(r, api_policy_set(ports, system), send_policy);
}

static esp_err_t put_name(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    char name[API_NAME_MAX + 1];
    if (!rest_json_name_put(body, r->content_len, name, sizeof name))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, NAME_DETAIL);
    api_err_t err = api_name_set(name, strlen(name));
    if (err == API_ERR_BAD_ARG) return send_error(r, HTTP_400, ERR_BAD_REQUEST, NAME_DETAIL);
    return send_api_result(r, err, get_info);
}

static esp_err_t get_events(httpd_req_t *r) {
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    esp_err_t err = rest_sse_open(r);
    if (err == ESP_ERR_NO_MEM) return send_error(r, HTTP_503, ERR_TOO_MANY, NULL);
    if (err == ESP_ERR_INVALID_ARG) return send_error(r, HTTP_400, ERR_BAD_REQUEST, "include: log, debug (debug builds)");
    return err;
}

static esp_err_t send_ota_error(httpd_req_t *r, ota_result_t result) {
    switch (result) {
    case OTA_RESULT_BUSY:     return send_error(r, HTTP_409, ERR_OTA_BUSY, "another transport is flashing");
    case OTA_RESULT_BAD_SIZE: return send_error(r, HTTP_413, ERR_TOO_LARGE, "image empty or larger than the slot");
    case OTA_RESULT_VALIDATE: return send_error(r, HTTP_400, ERR_BAD_IMAGE, NULL);
    case OTA_RESULT_NO_SLOT:  return send_error(r, HTTP_500, ERR_NO_SLOT, NULL);
    default:                  return send_error(r, HTTP_500, ERR_FLASH, NULL);
    }
}

// The signed digest an upload declares, checked before a byte is flashed. false after replying.
static bool declared_digest(httpd_req_t *r, rest_auth_t *a, uint8_t digest[REST_AUTH_IMAGE_DIGEST], esp_err_t *reply) {
    char hex[2 * REST_AUTH_IMAGE_DIGEST + 1];
    if (httpd_req_get_hdr_value_str(r, REST_AUTH_DIGEST_HEADER, hex, sizeof hex) != ESP_OK
        || !bytes_from_hex(hex, digest, REST_AUTH_IMAGE_DIGEST)) {
        *reply = send_error(r, HTTP_401, ERR_BAD_SIGNATURE, "uploads need " REST_AUTH_DIGEST_HEADER);
        return false;
    }
    return accepted(r, rest_auth_verify(a, digest, REST_AUTH_IMAGE_DIGEST), reply);
}

// The image body into the inactive slot, after ota_begin; with a digest, the image must hash to it.
// false once it's aborted.
static bool receive_image(httpd_req_t *r, rest_auth_t *signature, const uint8_t *digest, esp_err_t *reply) {
    static uint8_t chunk[OTA_CHUNK];   // static: one handler runs at a time, keeps 1 KB off the stack
    if (signature && !rest_auth_image_start(signature)) {
        ota_abort(&OTA_OWNER);
        *reply = send_json(r, HTTP_500, ERR_INTERNAL);
        return false;
    }
    bool failed = false;
    int stalls = 0;
    for (size_t got = 0; got < r->content_len && !failed;) {
        size_t want = r->content_len - got < sizeof chunk ? r->content_len - got : sizeof chunk;
        int n = httpd_req_recv(r, (char *)chunk, want);
        if (n == HTTPD_SOCK_ERR_TIMEOUT && ++stalls <= OTA_STALL_RETRIES) {
            ESP_LOGW(TAG, "ota upload stalled at %u/%u B, waiting", (unsigned)got, (unsigned)r->content_len);
            continue;
        }
        if (n <= 0) {
            ESP_LOGW(TAG, "ota upload cut at %u/%u B", (unsigned)got, (unsigned)r->content_len);
            *reply = ESP_FAIL;   // the server drops the connection
            failed = true;
            continue;
        }
        // A refusal replies, then httpd drains the rest (at most a slot): closing on unread bytes resets it.
        ota_result_t result = ota_write(&OTA_OWNER, chunk, (size_t)n);
        if (result != OTA_RESULT_OK) {
            *reply = send_ota_error(r, result);
            failed = true;
            continue;
        }
        if (signature && !rest_auth_image_update(signature, chunk, (size_t)n)) {
            *reply = send_json(r, HTTP_500, ERR_INTERNAL);
            failed = true;
            continue;
        }
        got += (size_t)n;
        stalls = 0;
    }
    if (failed) {
        if (signature) rest_auth_image_abort(signature);
        ota_abort(&OTA_OWNER);
        return false;
    }
    if (signature && !rest_auth_image_matches(signature, digest)) {   // before it can boot
        ota_abort(&OTA_OWNER);
        *reply = send_error(r, HTTP_400, ERR_BAD_IMAGE, "image doesn't hash to " REST_AUTH_DIGEST_HEADER);
        return false;
    }
    return true;
}

// Streams the body into the inactive slot; the image is staged, not booted, until /v1/reboot.
static esp_err_t post_ota(httpd_req_t *r) {
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    rest_auth_t signature;
    uint8_t digest[REST_AUTH_IMAGE_DIGEST];
    if (WIFI_SIGNED && !(signature_of(r, &signature, &reply) && declared_digest(r, &signature, digest, &reply)))
        return reply;   // before a byte is flashed
    ota_result_t result = ota_begin(&OTA_OWNER, (uint32_t)r->content_len);
    if (result != OTA_RESULT_OK) return send_ota_error(r, result);
    ESP_LOGI(TAG, "ota upload %u B", (unsigned)r->content_len);
    led_set_ota(LED_LINK_WIFI, true);
    bool received = receive_image(r, WIFI_SIGNED ? &signature : NULL, digest, &reply);
    if (received) result = ota_end(&OTA_OWNER);
    led_set_ota(LED_LINK_WIFI, false);
    if (!received) return reply;
    if (result != OTA_RESULT_OK) return send_ota_error(r, result);
    return send_json(r, HTTP_200, STAGED_JSON);
}

static void reboot_now(void *arg) {
    (void)arg;
    esp_restart();
}

static esp_err_t post_reboot(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    if (!read_write(r, body, sizeof body, false, &reply)) return reply;
    ESP_LOGI(TAG, "reboot requested");
    esp_err_t err = timer_start_once_ms(s_reboot_timer, REBOOT_DELAY_MS);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) {   // INVALID_STATE: already pending
        ESP_LOGE(TAG, "reboot timer start failed: %s", esp_err_to_name(err));
        return send_error(r, HTTP_500, ERR_HARDWARE, "reboot not scheduled");
    }
    return send_json(r, HTTP_200, REBOOTING_JSON);
}

static esp_err_t get_auth_counter(httpd_req_t *r) {
    esp_err_t reply;
    if (refused_on_setup(r, &reply)) return reply;
    char json[RESP_MAX];
    return send_encoded(r, HTTP_200, rest_json_counter(auth_counter(), json, sizeof json), json);
}

// Window only, unsigned: this is how a client gets its first secret, on any network.
static esp_err_t post_auth_secrets(httpd_req_t *r) {
    char body[REST_BODY_MAX];
    esp_err_t reply;
    if (!read_body(r, body, sizeof body, &reply)) return reply;
    uint8_t secret[AUTH_SECRET_LEN];
    if (!rest_json_secret_put(body, r->content_len, secret))
        return send_error(r, HTTP_400, ERR_BAD_REQUEST, "expected {\"secret\":\"<64 hex>\"}");
    if (!enrolled(r, secret, &reply)) return reply;
    esp_err_t sent = send_json(r, HTTP_200, ENROLLED_JSON);
    pairing_close("enrolled");   // one per window, as on BLE; after the reply, as closing can take the setup AP down
    return sent;
}

// With a close_fn set, closing the socket is ours to do.
static void on_session_closed(httpd_handle_t server, int fd) {
    (void)server;
    rest_sse_closed(fd);
    close(fd);
}

static const httpd_uri_t ROUTES[] = {
    { .uri = "/", .method = HTTP_GET, .handler = get_setup_page },
    { .uri = "/v1/info", .method = HTTP_GET, .handler = get_info },
    { .uri = "/v1/wifi", .method = HTTP_GET, .handler = get_wifi },
    { .uri = "/v1/wifi", .method = HTTP_PUT, .handler = put_wifi },
    { .uri = "/v1/wifi", .method = HTTP_DELETE, .handler = delete_wifi },
    { .uri = "/v1/ports", .method = HTTP_GET, .handler = get_ports },
    { .uri = "/v1/ports", .method = HTTP_PUT, .handler = put_ports },
    { .uri = PORT_PREFIX "*", .method = HTTP_PUT, .handler = put_port },
    { .uri = PORT_PREFIX "*", .method = HTTP_POST, .handler = post_port },
    { .uri = "/v1/policy", .method = HTTP_GET, .handler = get_policy },
    { .uri = "/v1/policy", .method = HTTP_PUT, .handler = put_policy },
    { .uri = "/v1/name", .method = HTTP_PUT, .handler = put_name },
    { .uri = "/v1/events", .method = HTTP_GET, .handler = get_events },
    { .uri = "/v1/ota", .method = HTTP_POST, .handler = post_ota },
    { .uri = "/v1/reboot", .method = HTTP_POST, .handler = post_reboot },
};

static const httpd_uri_t AUTH_ROUTES[] = {
    { .uri = "/v1/auth/counter", .method = HTTP_GET, .handler = get_auth_counter },
    { .uri = "/v1/auth/secrets", .method = HTTP_POST, .handler = post_auth_secrets },
};

#if CONFIG_APP_DEBUG_HOOKS
// The debug build's test hooks: open and unsigned in every mode, setup network included, like BLE `debug`.
static esp_err_t get_debug(httpd_req_t *r) {
    char json[RESP_MAX];
    bool encoded = rest_json_debug(led_pattern_name(led_current()), pairing_is_open(), json, sizeof json);
    return send_encoded(r, HTTP_200, encoded, json);
}

static esp_err_t post_debug(httpd_req_t *r) {
    char body[REST_BODY_MAX], command[DEBUG_CMD_MAX];
    esp_err_t reply;
    if (!read_body(r, body, sizeof body, &reply)) return reply;
    esp_err_t err = rest_json_debug_put(body, r->content_len, command, sizeof command) ? debug_command(command)
                                                                                     : ESP_ERR_INVALID_ARG;
    switch (err) {
    case ESP_OK:                break;
    case ESP_ERR_INVALID_ARG:   return send_error(r, HTTP_400, ERR_BAD_REQUEST,
                                                  "expected {\"command\":\"button <ms>|reboot|factory\"}");
    case ESP_ERR_INVALID_STATE: return send_error(r, HTTP_409, ERR_PENDING, "another command is on its way");
    default:                    return send_json(r, HTTP_500, ERR_INTERNAL);
    }
    return get_debug(r);
}

static const httpd_uri_t DEBUG_ROUTES[] = {
    { .uri = "/v1/debug", .method = HTTP_GET, .handler = get_debug },
    { .uri = "/v1/debug", .method = HTTP_POST, .handler = post_debug },
};
#endif

#define COUNT(a) (sizeof(a) / sizeof((a)[0]))

static esp_err_t register_routes(httpd_handle_t server, const httpd_uri_t *routes, size_t count) {
    for (size_t i = 0; i < count; i++)
        ESP_RETURN_ON_ERROR(httpd_register_uri_handler(server, &routes[i]), TAG, "route %s", routes[i].uri);
    return ESP_OK;
}

esp_err_t rest_init(const char *device_id) {
    strncpy(s_device_id, device_id, sizeof s_device_id - 1);
    s_device_id[sizeof s_device_id - 1] = '\0';
    ESP_RETURN_ON_ERROR(timer_create_named(reboot_now, "rest_reboot", &s_reboot_timer), TAG, "reboot timer");
    if (WIFI_SIGNED && !pairing_add_observer(on_window)) return ESP_ERR_NO_MEM;
    httpd_config_t cfg = HTTPD_DEFAULT_CONFIG();
    cfg.server_port = WIFI_HTTP_PORT;
    cfg.max_uri_handlers = MAX_URI_HANDLERS;
    cfg.stack_size = STACK_SIZE;
    cfg.uri_match_fn = httpd_uri_match_wildcard;
    cfg.lru_purge_enable = true;
    cfg.close_fn = on_session_closed;   // a stuck client can't starve the rest
    httpd_handle_t server;
    ESP_RETURN_ON_ERROR(httpd_start(&server, &cfg), TAG, "httpd_start");
    ESP_RETURN_ON_ERROR(register_routes(server, ROUTES, COUNT(ROUTES)), TAG, "routes");
    ESP_RETURN_ON_ERROR(httpd_register_err_handler(server, HTTPD_404_NOT_FOUND, not_found), TAG, "404");
    if (WIFI_SIGNED) ESP_RETURN_ON_ERROR(register_routes(server, AUTH_ROUTES, COUNT(AUTH_ROUTES)), TAG, "routes");
#if CONFIG_APP_DEBUG_HOOKS
    ESP_RETURN_ON_ERROR(register_routes(server, DEBUG_ROUTES, COUNT(DEBUG_ROUTES)), TAG, "routes");
#endif
    ESP_RETURN_ON_ERROR(rest_sse_init(server), TAG, "events");
    ESP_LOGI(TAG, "listening port=%d", WIFI_HTTP_PORT);
    return ESP_OK;
}
