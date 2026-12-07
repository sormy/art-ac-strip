// rest.c with CONFIG_APP_LAN_SECURITY_HMAC=1 (see CMakeLists), over the real auth and pairing modules.
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "api.h"
#include "auth.h"
#include "debug.h"
#include "esp_http_server.h"
#include "esp_system.h"
#include "ota.h"
#include "pairing.h"
#include "ports.h"
#include "psa/crypto.h"
#include "rest.h"
#include "rest_auth.h"
#include "tinytest.h"
#include "wifi.h"

extern char         g_fake_wifi_call[];
extern wifi_result_t g_fake_wifi_result;
extern bool         g_fake_wifi_on_setup;
extern ota_result_t g_fake_ota_begin_ret, g_fake_ota_write_ret, g_fake_ota_end_ret;
extern int          g_fake_ota_begin_calls, g_fake_ota_write_calls, g_fake_ota_end_calls, g_fake_ota_abort_calls;
extern port_mask_t  g_fake_ports_state;
extern ports_sm_err_t g_fake_ports_set_ret;
extern int          g_stub_nvs_set_blob_err;
extern int          g_fake_ports_set_port_calls;
extern uint8_t      g_fake_ports_last_port;
void fake_wifi_reset(void);
void nvs_stub_reset(void);

#define DEVICE "art-ac-strip-a1b2c3"
#define IMAGE  "an image, flashed in chunks"

static uint8_t s_secret[AUTH_SECRET_LEN];

static void make_secret(uint8_t out[AUTH_SECRET_LEN], uint8_t seed) {
    for (int i = 0; i < AUTH_SECRET_LEN; i++) out[i] = (uint8_t)(seed + i);
}

static void reset(void) {
    stub_httpd_reset();
    fake_wifi_reset();
    nvs_stub_reset();
    g_fake_ports_state = port_mask_zero();
    g_fake_ports_set_ret = PORTS_SM_OK;
    g_fake_ports_set_port_calls = 0;
    g_fake_ota_begin_ret = g_fake_ota_write_ret = g_fake_ota_end_ret = OTA_RESULT_OK;
    g_fake_ota_begin_calls = g_fake_ota_write_calls = g_fake_ota_end_calls = g_fake_ota_abort_calls = 0;
    g_stub_psa_hash_err = PSA_SUCCESS;
    g_stub_psa_hash_aborts = 0;
    g_stub_esp_restart_calls = 0;
    TT_ASSERT_EQ(auth_init(), ESP_OK);
    TT_ASSERT_EQ(pairing_init(), ESP_OK);
    TT_ASSERT_EQ(api_init(), ESP_OK);
    TT_ASSERT_EQ(debug_init(), ESP_OK);
    TT_ASSERT_EQ(rest_init(DEVICE), ESP_OK);
    make_secret(s_secret, 1);
    TT_ASSERT_EQ(auth_enroll(s_secret), ESP_OK);
}

static bool body_has(const char *needle) { return strstr(g_stub_httpd_body, needle) != NULL; }
static bool status_is(const char *status) { return strcmp(g_stub_httpd_status, status) == 0; }

static const char *method_name(httpd_method_t m) {
    return m == HTTP_PUT ? "PUT" : m == HTTP_POST ? "POST" : "DELETE";
}

// Sets the signature headers for METHOD path counter over payload, as a client signs.
static void sign_with(const uint8_t secret[AUTH_SECRET_LEN], httpd_method_t method, const char *path,
                      uint64_t counter, const uint8_t *payload, size_t len) {
    uint8_t msg[512];
    int n = snprintf((char *)msg, sizeof msg, "%s\n%s\n%" PRIu64 "\n", method_name(method), path, counter);
    memcpy(msg + n, payload, len);
    uint8_t key[AUTH_SECRET_LEN], mac[32];
    stub_hmac_fake(secret, AUTH_SECRET_LEN, (const uint8_t *)REST_AUTH_KEY_LABEL, strlen(REST_AUTH_KEY_LABEL), key);
    stub_hmac_fake(key, AUTH_SECRET_LEN, msg, (size_t)n + len, mac);
    char counter_str[24], sig[2 * AUTH_TAG_LEN + 1];
    snprintf(counter_str, sizeof counter_str, "%" PRIu64, counter);
    for (int i = 0; i < AUTH_TAG_LEN; i++) snprintf(sig + 2 * i, 3, "%02x", mac[i]);
    stub_httpd_header("X-Strip-Counter", counter_str);
    stub_httpd_header("X-Strip-Signature", sig);
}

static esp_err_t signed_request(httpd_method_t method, const char *path, const char *body, uint64_t counter) {
    const char *payload = body ? body : "";
    sign_with(s_secret, method, path, counter, (const uint8_t *)payload, strlen(payload));
    return stub_httpd_request(method, path, body);
}

static void unsigned_headers(void) {
    stub_httpd_header("X-Strip-Counter", NULL);
    stub_httpd_header("X-Strip-Signature", NULL);
    stub_httpd_header("X-Strip-Image-Digest", NULL);
}

static void test_signed_write_applies_reads_stay_open(void) {
    reset();
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/2", "{\"on\":true}", 1), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ports_last_port, 2);
    unsigned_headers();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/ports", NULL), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
}

typedef struct {
    httpd_method_t method;
    const char    *path;
    const char    *body;
} write_t;

static const write_t WRITES[] = {
    { HTTP_PUT, "/v1/ports", "{\"on\":[true,true,true,true,true,true]}" },
    { HTTP_PUT, "/v1/ports/0", "{\"on\":true}" },
    { HTTP_POST, "/v1/ports/0/toggle", NULL },
    { HTTP_PUT, "/v1/policy", "{\"system\":\"on\",\"ports\":[\"on\",\"on\",\"on\",\"on\",\"on\",\"on\"]}" },
    { HTTP_POST, "/v1/reboot", NULL },
    { HTTP_PUT, "/v1/name", "{\"name\":\"Desk\"}" },
    { HTTP_PUT, "/v1/wifi", "{\"mode\":\"ap\"}" },
    { HTTP_DELETE, "/v1/wifi", NULL },
    { HTTP_POST, "/v1/ota", IMAGE },
};

static void test_every_write_needs_a_signature(void) {
    for (size_t i = 0; i < sizeof WRITES / sizeof WRITES[0]; i++) {
        reset();
        TT_ASSERT_EQ(stub_httpd_request(WRITES[i].method, WRITES[i].path, WRITES[i].body), ESP_OK);
        TT_ASSERT(status_is("401 Unauthorized"));
        TT_ASSERT(body_has("\"error\":\"bad_signature\""));
        TT_ASSERT_EQ(g_fake_ports_set_port_calls, 0);
        TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
        TT_ASSERT_EQ(g_fake_ota_begin_calls, 0);   // refused before a byte is flashed
    }
}

static void test_bad_signatures_are_refused(void) {
    reset();
    uint8_t stranger[AUTH_SECRET_LEN];
    make_secret(stranger, 99);
    const char *body = "{\"on\":true}";
    sign_with(stranger, HTTP_PUT, "/v1/ports/0", 1, (const uint8_t *)body, strlen(body));
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/ports/0", body), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // unenrolled secret

    sign_with(s_secret, HTTP_PUT, "/v1/ports/0", 2, (const uint8_t *)body, strlen(body));
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/ports/1", body), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // signed for another outlet

    sign_with(s_secret, HTTP_PUT, "/v1/ports/0", 3, (const uint8_t *)body, strlen(body));
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/ports/0", "{\"on\":false}"), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // body changed in flight

    stub_httpd_header("X-Strip-Counter", "04");
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/ports/0", body), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // malformed header
    TT_ASSERT_EQ(g_fake_ports_set_port_calls, 0);
}

static void test_replay_is_refused_across_transports(void) {
    reset();
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/0", "{\"on\":true}", 5), ESP_OK);
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/0", "{\"on\":true}", 5), ESP_OK);
    TT_ASSERT(status_is("409 Conflict"));
    TT_ASSERT(body_has("\"error\":\"stale_counter\""));

    uint8_t ble[1 + 8] = { 0x02 };   // a BLE command, framed cmd ‖ counter(LE64), at counter 9
    ble[1] = 9;
    uint8_t mac[32];
    stub_hmac_fake(s_secret, AUTH_SECRET_LEN, ble, sizeof ble, mac);
    TT_ASSERT_EQ(auth_check(NULL, ble, sizeof ble, 9, mac), AUTH_OK);
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/1", "{\"on\":true}", 9), ESP_OK);
    TT_ASSERT(status_is("409 Conflict"));                     // 9 is spent on BLE
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/1", "{\"on\":true}", 10), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
}

static void test_counter(void) {
    reset();
    TT_ASSERT_EQ(signed_request(HTTP_POST, "/v1/ports/0/toggle", NULL, 41), ESP_OK);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/auth/counter", NULL), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("{\"counter\":\"41\"}"));
    g_fake_wifi_on_setup = true;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_GET, "/v1/auth/counter", NULL), ESP_OK);
    TT_ASSERT(status_is("403 Forbidden"));
}

#define NEW_SECRET_JSON "{\"secret\":\"6363636363636363636363636363636363636363636363636363636363636363\"}"

static void test_enroll_needs_the_window_and_closes_it(void) {
    reset();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/auth/secrets", NEW_SECRET_JSON), ESP_OK);
    TT_ASSERT(status_is("403 Forbidden"));
    TT_ASSERT(body_has("\"error\":\"window_closed\""));

    pairing_open();
    g_fake_wifi_on_setup = true;   // the setup network serves enrollment
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/auth/secrets", "{\"secret\":\"63\"}"), ESP_OK);
    TT_ASSERT(status_is("400 Bad Request"));
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/auth/secrets", NEW_SECRET_JSON), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(body_has("{\"enrolled\":true}"));
    TT_ASSERT(!pairing_is_open());

    g_fake_wifi_on_setup = false;
    memset(s_secret, 0x63, sizeof s_secret);
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/0", "{\"on\":true}", 1), ESP_OK);
    TT_ASSERT(status_is("200 OK"));                           // the new secret signs
}

static void test_enroll_failures(void) {
    reset();
    for (uint8_t i = 2; i <= AUTH_MAX_SECRETS; i++) {
        uint8_t s[AUTH_SECRET_LEN];
        make_secret(s, i);
        auth_enroll(s);
    }
    pairing_open();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/auth/secrets", NEW_SECRET_JSON), ESP_OK);
    TT_ASSERT(status_is("409 Conflict"));
    TT_ASSERT(body_has("\"error\":\"table_full\""));

    reset();
    pairing_open();
    g_stub_nvs_set_blob_err = ESP_FAIL;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/auth/secrets", NEW_SECRET_JSON), ESP_OK);
    TT_ASSERT(status_is("500 Internal Server Error"));
    TT_ASSERT(pairing_is_open());                             // nothing admitted, the window stays
}

static void test_wifi_in_the_window_needs_no_signature(void) {
    reset();
    pairing_open();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"station\",\"ssid\":\"home\",\"psk\":\"hunter22\"}"),
                 ESP_OK);
    TT_ASSERT(status_is("202 Accepted"));
    TT_ASSERT(strcmp(g_fake_wifi_call, "join") == 0);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_DELETE, "/v1/wifi", NULL), ESP_OK);
    TT_ASSERT(strcmp(g_fake_wifi_call, "forget") == 0);
}

static void test_wifi_signed_outside_the_window(void) {
    reset();
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/wifi", "{\"mode\":\"ap\"}", 1), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT(strcmp(g_fake_wifi_call, "ap") == 0);
}

#define WIFI_WITH_SECRET "{\"mode\":\"ap\",\"secret\":\"6363636363636363636363636363636363636363636363636363636363636363\"}"

static void test_wifi_enrolls_a_secret_in_the_window_only(void) {
    reset();
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_SECRET, 1), ESP_OK);
    TT_ASSERT(status_is("403 Forbidden"));
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');                  // refused whole

    pairing_open();
    unsigned_headers();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_SECRET), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    memset(s_secret, 0x63, sizeof s_secret);
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/0", "{\"on\":true}", 2), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
}

#define WIFI_WITH_OTHER_SECRET "{\"mode\":\"ap\",\"secret\":\"6464646464646464646464646464646464646464646464646464646464646464\"}"

static void test_wifi_admits_one_secret_per_window(void) {
    reset();
    pairing_open();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_SECRET), ESP_OK);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_SECRET), ESP_OK);
    TT_ASSERT(status_is("200 OK"));                           // resending it is fine
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_OTHER_SECRET), ESP_OK);
    TT_ASSERT(status_is("403 Forbidden"));
    pairing_close("test");
    pairing_open();
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_OTHER_SECRET), ESP_OK);
    TT_ASSERT(status_is("200 OK"));                           // a new window, a new secret
}

static void test_wifi_bad_credentials_enroll_nothing(void) {
    reset();
    pairing_open();
    g_fake_wifi_result = WIFI_ERR_BAD_ARG;
    TT_ASSERT_EQ(stub_httpd_request(HTTP_PUT, "/v1/wifi", WIFI_WITH_SECRET), ESP_OK);
    TT_ASSERT(status_is("400 Bad Request"));
    TT_ASSERT_EQ(g_fake_wifi_call[0], '\0');
    memset(s_secret, 0x63, sizeof s_secret);
    TT_ASSERT_EQ(signed_request(HTTP_PUT, "/v1/ports/0", "{\"on\":true}", 1), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // never enrolled
}

static void sign_image(const char *image, uint64_t counter) {
    uint8_t digest[32];
    stub_sha256_fake((const uint8_t *)image, strlen(image), digest);
    sign_with(s_secret, HTTP_POST, "/v1/ota", counter, digest, sizeof digest);
    char hex[2 * sizeof digest + 1];
    for (size_t i = 0; i < sizeof digest; i++) snprintf(hex + 2 * i, 3, "%02x", digest[i]);
    stub_httpd_header("X-Strip-Image-Digest", hex);
}

static void test_signed_ota_stages(void) {
    reset();
    sign_image(IMAGE, 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("200 OK"));
    TT_ASSERT_EQ(g_fake_ota_end_calls, 1);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 0);
}

static void test_ota_of_another_image_never_activates(void) {
    reset();
    sign_image("the image that was signed", 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("400 Bad Request"));
    TT_ASSERT(body_has("\"error\":\"bad_image\""));
    TT_ASSERT_EQ(g_fake_ota_end_calls, 0);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);

    sign_image(IMAGE, 2);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT_EQ(g_fake_ota_end_calls, 1);
}

static void test_ota_refused_before_flashing(void) {
    reset();
    sign_image(IMAGE, 1);
    stub_httpd_header("X-Strip-Signature", "00000000000000000000000000000000");
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // forged

    sign_image(IMAGE, 1);
    stub_httpd_header("X-Strip-Image-Digest", NULL);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("401 Unauthorized"));                 // no declared digest

    sign_image(IMAGE, 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    sign_image(IMAGE, 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("409 Conflict"));                     // a replayed upload
    TT_ASSERT_EQ(g_fake_ota_begin_calls, 1);                  // only the good one touched flash
}

static void test_ota_hash_failures_abort(void) {
    reset();
    g_stub_psa_hash_err = -1;
    sign_image(IMAGE, 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT(status_is("500 Internal Server Error"));
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);

    reset();
    g_fake_ota_write_ret = OTA_RESULT_FLASH;
    sign_image(IMAGE, 1);
    TT_ASSERT_EQ(stub_httpd_request(HTTP_POST, "/v1/ota", IMAGE), ESP_OK);
    TT_ASSERT_EQ(g_fake_ota_abort_calls, 1);
    TT_ASSERT_EQ(g_stub_psa_hash_aborts, 1);                  // the digest is dropped with the upload
}

TT_MAIN(
    TT_RUN(test_signed_write_applies_reads_stay_open);
    TT_RUN(test_every_write_needs_a_signature);
    TT_RUN(test_bad_signatures_are_refused);
    TT_RUN(test_replay_is_refused_across_transports);
    TT_RUN(test_counter);
    TT_RUN(test_enroll_needs_the_window_and_closes_it);
    TT_RUN(test_enroll_failures);
    TT_RUN(test_wifi_in_the_window_needs_no_signature);
    TT_RUN(test_wifi_signed_outside_the_window);
    TT_RUN(test_wifi_enrolls_a_secret_in_the_window_only);
    TT_RUN(test_signed_ota_stages);
    TT_RUN(test_ota_of_another_image_never_activates);
    TT_RUN(test_ota_refused_before_flashing);
    TT_RUN(test_wifi_admits_one_secret_per_window);
    TT_RUN(test_wifi_bad_credentials_enroll_nothing);
    TT_RUN(test_ota_hash_failures_abort);
)
