#include <stdio.h>
#include <string.h>

#include "rest_json.h"
#include "tinytest.h"

#define BUF 320

static char out[BUF];

static void test_info(void) {
    rest_info_t info = { .id = "art-ac-strip-a1b2c3", .firmware = "1.2.3", .ports = 6 };
    TT_ASSERT(rest_json_info(&info, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"version\":1,\"ports\":6,\"id\":\"art-ac-strip-a1b2c3\",\"name\":null,"
                          "\"firmware\":\"1.2.3\",\"security\":\"open\"}") == 0);
    info.name = "Grow \"A\"";
    TT_ASSERT(rest_json_info(&info, out, sizeof out));
    TT_ASSERT(strstr(out, "\"name\":\"Grow \\\"A\\\"\"") != NULL);   // escaped, not spliced
}

static void test_nul_bodies_refused(void) {
    rest_wifi_put_t w;
    const char *escaped = "{\"mode\":\"station\",\"ssid\":\"home\\u0000x\",\"psk\":\"password1\"}";
    TT_ASSERT(!rest_json_wifi_put(escaped, strlen(escaped), &w));
    const char raw[] = "{\"mode\":\"station\",\"ssid\":\"h\0x\",\"psk\":\"password1\"}";
    TT_ASSERT(!rest_json_wifi_put(raw, sizeof raw - 1, &w));
}

static void test_name_put(void) {
    char name[8];
    struct { const char *body; bool ok; const char *want; } cases[] = {
        { "{\"name\":\"Desk\"}", true, "Desk" },
        { "{\"name\":null}", true, "" },
        { "{\"name\":\"\"}", false, NULL },          // null clears; "" is a mistake
        { "{\"name\":7}", false, NULL },
        { "{}", false, NULL },
        { "{\"name\":\"12345678\"}", false, NULL },  // past cap
        { "[]", false, NULL },
        { "{\"name\":\"a\\u0000b\"}", false, NULL },   // cJSON would truncate it to "a"
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        bool ok = rest_json_name_put(cases[i].body, strlen(cases[i].body), name, sizeof name);
        TT_ASSERT_EQ(ok, cases[i].ok);
        if (ok) TT_ASSERT(strcmp(name, cases[i].want) == 0);
    }
}

static void test_encoders_refuse_small_buffer(void) {
    rest_info_t info = { .id = "x", .firmware = "1", .ports = 1 };
    TT_ASSERT(!rest_json_info(&info, out, 8));
    TT_ASSERT(!rest_json_error("bad_request", NULL, out, 8));
    port_mask_t mask = port_mask_zero();
    TT_ASSERT(!rest_json_ports(&mask, out, 8));
    port_power_on_policy_t ports[PORTS_COUNT] = { 0 };
    TT_ASSERT(!rest_json_policy(ports, PORT_POLICY_OFF, out, 8));
}

static void test_ports(void) {
    port_mask_t mask = port_mask_from_u32(0x05);
    TT_ASSERT(rest_json_ports(&mask, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"on\":[true,false,true,false,false,false]}") == 0);
}

static void test_policy(void) {
    port_power_on_policy_t ports[PORTS_COUNT] = { PORT_POLICY_OFF, PORT_POLICY_ON, PORT_POLICY_LAST_STATE,
                                                  PORT_POLICY_INHERIT };
    TT_ASSERT(rest_json_policy(ports, PORT_POLICY_LAST_STATE, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"system\":\"last\",\"ports\":[\"off\",\"on\",\"last\",\"inherit\",\"off\",\"off\"]}") == 0);
}

typedef struct {
    const char *body;
    bool        ok;
    uint32_t    mask;
} ports_case_t;

static void test_ports_put(void) {
    ports_case_t cases[] = {
        { "{\"on\":[true,false,true,false,false,true]}", true, 0x25 },
        { "{\"on\":[false,false,false,false,false,false],\"x\":1}", true, 0 },   // unknown field ignored
        { "{\"on\":[true,false,true,false,false]}", false, 0 },                   // N - 1
        { "{\"on\":[true,false,true,false,false,true,true]}", false, 0 },         // N + 1
        { "{\"on\":[1,0,1,0,0,0]}", false, 0 },                                   // not bools
        { "{\"on\":true}", false, 0 },
        { "{}", false, 0 },
        { "[true]", false, 0 },
        { "{\"on\":[", false, 0 },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        port_mask_t mask;
        TT_ASSERT_EQ(rest_json_ports_put(cases[i].body, strlen(cases[i].body), &mask), cases[i].ok);
        if (cases[i].ok) TT_ASSERT_EQ(port_mask_lo32(&mask), cases[i].mask);
    }
}

typedef struct {
    const char *body;
    bool        ok;
    bool        on;
} port_case_t;

static void test_port_put(void) {
    port_case_t cases[] = {
        { "{\"on\":true}", true, true },
        { "{\"on\":false,\"x\":\"y\"}", true, false },
        { "{\"on\":1}", false, false },
        { "{\"on\":null}", false, false },
        { "{}", false, false },
        { "true", false, false },
        { "", false, false },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        bool on = !cases[i].on;
        TT_ASSERT_EQ(rest_json_port_put(cases[i].body, strlen(cases[i].body), &on), cases[i].ok);
        if (cases[i].ok) TT_ASSERT_EQ(on, cases[i].on);
    }
}

typedef struct {
    const char            *body;
    bool                   ok;
    port_power_on_policy_t system;
    port_power_on_policy_t first;
} policy_case_t;

#define SIX(p) "[\"" p "\",\"off\",\"off\",\"off\",\"off\",\"off\"]"

static void test_policy_put(void) {
    policy_case_t cases[] = {
        { "{\"system\":\"last\",\"ports\":" SIX("inherit") "}", true, PORT_POLICY_LAST_STATE, PORT_POLICY_INHERIT },
        { "{\"ports\":" SIX("on") ",\"system\":\"off\",\"v\":2}", true, PORT_POLICY_OFF, PORT_POLICY_ON },
        { "{\"system\":\"inherit\",\"ports\":" SIX("on") "}", true, PORT_POLICY_INHERIT, PORT_POLICY_ON },   // api's call
        { "{\"system\":\"last_state\",\"ports\":" SIX("on") "}", false, 0, 0 },
        { "{\"system\":\"on\",\"ports\":" SIX("sometimes") "}", false, 0, 0 },
        { "{\"system\":3,\"ports\":" SIX("on") "}", false, 0, 0 },
        { "{\"system\":\"on\",\"ports\":[\"on\"]}", false, 0, 0 },
        { "{\"system\":\"on\",\"ports\":[0,0,0,0,0,0]}", false, 0, 0 },
        { "{\"system\":\"on\"}", false, 0, 0 },   // a PUT replaces it all
        { "{\"ports\":" SIX("on") "}", false, 0, 0 },
        { "[]", false, 0, 0 },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        port_power_on_policy_t ports[PORTS_COUNT], system;
        TT_ASSERT_EQ(rest_json_policy_put(cases[i].body, strlen(cases[i].body), ports, &system), cases[i].ok);
        if (!cases[i].ok) continue;
        TT_ASSERT_EQ(system, cases[i].system);
        TT_ASSERT_EQ(ports[0], cases[i].first);
        TT_ASSERT_EQ(ports[PORTS_COUNT - 1], PORT_POLICY_OFF);
    }
}

static void test_wifi_status_connected(void) {
    wifi_status_t s = { .mode = WIFI_SM_MODE_STATION, .state = WIFI_SM_CONNECTED, .rssi = -55, .ip = 0x0a01a8c0u };
    strcpy(s.ssid, "home");
    TT_ASSERT(rest_json_wifi_status(&s, false, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"mode\":\"station\",\"state\":\"connected\",\"setup\":false,\"window\":false,\"ssid\":\"home\","
                          "\"ip\":\"192.168.1.10\",\"clients\":0,\"rssi\":-55,\"error\":null}") == 0);
}

static void test_wifi_status_serving(void) {
    wifi_status_t s = { .mode = WIFI_SM_MODE_AP, .state = WIFI_SM_SERVING, .ip = 0x0104a8c0u, .clients = 2 };
    strcpy(s.ssid, "barn");
    TT_ASSERT(rest_json_wifi_status(&s, false, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"mode\":\"ap\",\"state\":\"serving\",\"setup\":false,\"window\":false,\"ssid\":\"barn\","
                          "\"ip\":\"192.168.4.1\",\"clients\":2,\"rssi\":null,\"error\":null}") == 0);
}

static void test_wifi_status_unknowns_are_null(void) {
    wifi_status_t s = { .state = WIFI_SM_IDLE, .setup = true, .last_error = WIFI_SM_ERR_AUTH, .rssi = -40 };
    TT_ASSERT(rest_json_wifi_status(&s, true, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"mode\":\"none\",\"state\":\"idle\",\"setup\":true,\"window\":true,\"ssid\":null,\"ip\":null,"
                          "\"clients\":0,\"rssi\":null,\"error\":\"auth_failed\"}") == 0);
}

static void test_error(void) {
    TT_ASSERT(rest_json_error("bad_port", "port 7 ≥ 6", out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"error\":\"bad_port\",\"detail\":\"port 7 ≥ 6\"}") == 0);
    TT_ASSERT(rest_json_error("too_large", NULL, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"error\":\"too_large\",\"detail\":null}") == 0);
}

typedef struct {
    const char    *body;
    bool           ok;
    wifi_sm_mode_t mode;
    const char    *ssid;
    const char    *psk;
} put_case_t;

static void test_wifi_put(void) {
    put_case_t cases[] = {
        { "{\"mode\":\"station\",\"ssid\":\"home\",\"psk\":\"hunter22\"}", true, WIFI_SM_MODE_STATION, "home", "hunter22" },
        { "{\"mode\":\"station\",\"ssid\":\"cafe\"}", true, WIFI_SM_MODE_STATION, "cafe", "" },   // open network
        { "{\"mode\":\"ap\"}", true, WIFI_SM_MODE_AP, "", "" },                                    // defaults
        { "{\"mode\":\"ap\",\"ssid\":\"barn\",\"psk\":\"hunter22\",\"x\":[1]}", true, WIFI_SM_MODE_AP, "barn", "hunter22" },
        { "{\"mode\":\"station\",\"ssid\":\"h\\u00e9\"}", true, WIFI_SM_MODE_STATION, "h\xc3\xa9", "" },   // escapes
        { "{\"ssid\":\"home\"}", false, 0, "", "" },                                                 // mode required
        { "{\"mode\":\"none\"}", false, 0, "", "" },                                                 // DELETE does that
        { "{\"mode\":\"stationary\"}", false, 0, "", "" },
        { "{\"mode\":1}", false, 0, "", "" },
        { "{\"mode\":\"station\",\"ssid\":7}", false, 0, "", "" },                                   // wrong type
        { "{\"mode\":\"station\",\"psk\":null}", false, 0, "", "" },
        { "[\"home\"]", false, 0, "", "" },
        { "{\"mode\":", false, 0, "", "" },                                                         // truncated
        { "", false, 0, "", "" },
        { "{\"mode\":\"ap\",\"ssid\":\"123456789012345678901234567890123\"}", false, 0, "", "" },   // 33 B: no cut
        { "{\"mode\":\"ap\",\"ssid\":\"12345678901234567890123456789012\"}", true, WIFI_SM_MODE_AP,
          "12345678901234567890123456789012", "" },
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; i++) {
        rest_wifi_put_t put;
        TT_ASSERT_EQ(rest_json_wifi_put(cases[i].body, strlen(cases[i].body), &put), cases[i].ok);
        if (!cases[i].ok) continue;
        TT_ASSERT_EQ(put.mode, cases[i].mode);
        TT_ASSERT(strcmp(put.ssid, cases[i].ssid) == 0);
        TT_ASSERT(strcmp(put.psk, cases[i].psk) == 0);
    }
}

static void test_wifi_put_respects_length(void) {
    const char *doc = "{\"mode\":\"ap\"}";
    char body[64];
    snprintf(body, sizeof body, "%strailing", doc);
    rest_wifi_put_t put;
    TT_ASSERT(rest_json_wifi_put(body, strlen(doc), &put));
    TT_ASSERT_EQ(put.mode, WIFI_SM_MODE_AP);
}

#define HEX64 "00112233445566778899aabbccddeeff00112233445566778899AABBCCDDEEFF"

static void test_secrets(void) {
    rest_wifi_put_t put;
    TT_ASSERT(rest_json_wifi_put("{\"mode\":\"ap\"}", 13, &put));
    TT_ASSERT(!put.has_secret);
    const char *with = "{\"mode\":\"ap\",\"secret\":\"" HEX64 "\"}";
    TT_ASSERT(rest_json_wifi_put(with, strlen(with), &put));
    TT_ASSERT(put.has_secret);
    TT_ASSERT_EQ(put.secret[31], 0xff);
    const char *bad[] = { "{\"mode\":\"ap\",\"secret\":\"0011\"}", "{\"mode\":\"ap\",\"secret\":7}" };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++) TT_ASSERT(!rest_json_wifi_put(bad[i], strlen(bad[i]), &put));

    uint8_t secret[AUTH_SECRET_LEN];
    const char *doc = "{\"secret\":\"" HEX64 "\"}";
    TT_ASSERT(rest_json_secret_put(doc, strlen(doc), secret));
    TT_ASSERT_EQ(secret[0], 0x00);
    TT_ASSERT_EQ(secret[1], 0x11);
    const char *missing[] = { "{}", "[]", "{\"secret\":\"" HEX64 "0\"}" };
    for (size_t i = 0; i < sizeof missing / sizeof missing[0]; i++)
        TT_ASSERT(!rest_json_secret_put(missing[i], strlen(missing[i]), secret));
}

static void test_counter(void) {
    char out[64];
    TT_ASSERT(rest_json_counter(UINT64_MAX, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"counter\":\"18446744073709551615\"}") == 0);
    TT_ASSERT(!rest_json_counter(124, out, 12));
}

static void test_debug(void) {
    char out[64], command[16];
    TT_ASSERT(rest_json_debug("BREATHE", true, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"led\":\"BREATHE\",\"window\":\"open\"}") == 0);
    TT_ASSERT(rest_json_debug("OFF", false, out, sizeof out));
    TT_ASSERT(strcmp(out, "{\"led\":\"OFF\",\"window\":\"closed\"}") == 0);
    const char *ok = "{\"command\":\"button 1500\",\"why\":1}";
    TT_ASSERT(rest_json_debug_put(ok, strlen(ok), command, sizeof command));
    TT_ASSERT(strcmp(command, "button 1500") == 0);
    const char *bad[] = { "{}", "{\"command\":5}", "[]", "nope", "{\"command\":\"far too long a command\"}" };
    for (size_t i = 0; i < sizeof bad / sizeof bad[0]; i++)
        TT_ASSERT(!rest_json_debug_put(bad[i], strlen(bad[i]), command, sizeof command));
}

TT_MAIN({
    TT_RUN(test_debug);
    TT_RUN(test_secrets);
    TT_RUN(test_counter);
    TT_RUN(test_info);
    TT_RUN(test_name_put);
    TT_RUN(test_nul_bodies_refused);
    TT_RUN(test_encoders_refuse_small_buffer);
    TT_RUN(test_ports);
    TT_RUN(test_policy);
    TT_RUN(test_ports_put);
    TT_RUN(test_port_put);
    TT_RUN(test_policy_put);
    TT_RUN(test_wifi_status_connected);
    TT_RUN(test_wifi_status_serving);
    TT_RUN(test_wifi_status_unknowns_are_null);
    TT_RUN(test_error);
    TT_RUN(test_wifi_put);
    TT_RUN(test_wifi_put_respects_length);
})
