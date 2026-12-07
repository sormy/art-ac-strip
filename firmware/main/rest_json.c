#include "rest_json.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include <cJSON.h>

#include "bytes.h"
#include "rest_auth.h"

#define IP_STR_LEN 16   // "255.255.255.255" + nul
#define KEY_ON     "on"
#define KEY_WINDOW "window"
#define KEY_SYSTEM "system"
#define KEY_PORTS  "ports"
#define KEY_SECRET "secret"
#define KEY_COMMAND "command"
#define KEY_NAME    "name"
#define JSON_NUL_ESCAPE "\\u0000"

static const char *const POLICY_NAMES[] = {
    [PORT_POLICY_OFF] = "off",
    [PORT_POLICY_ON] = "on",
    [PORT_POLICY_LAST_STATE] = "last",
    [PORT_POLICY_INHERIT] = "inherit",
};
#define POLICY_COUNT (sizeof POLICY_NAMES / sizeof POLICY_NAMES[0])

static bool print(cJSON *doc, char *out, size_t cap) {
    bool ok = doc != NULL && cJSON_PrintPreallocated(doc, out, (int)cap, false);
    cJSON_Delete(doc);
    return ok;
}

static void add_string_or_null(cJSON *doc, const char *key, const char *value) {
    if (value) cJSON_AddStringToObject(doc, key, value);
    else cJSON_AddNullToObject(doc, key);
}

bool rest_json_info(const rest_info_t *info, char *out, size_t cap) {
    cJSON *doc = cJSON_CreateObject();
    cJSON_AddNumberToObject(doc, "version", WIFI_API_VERSION);
    cJSON_AddNumberToObject(doc, "ports", info->ports);
    cJSON_AddStringToObject(doc, "id", info->id);
    add_string_or_null(doc, KEY_NAME, info->name);
    cJSON_AddStringToObject(doc, "firmware", info->firmware);
    cJSON_AddStringToObject(doc, "security", WIFI_LAN_SECURITY);
    return print(doc, out, cap);
}

bool rest_json_wifi_status(const wifi_status_t *status, bool window_open, char *out, size_t cap) {
    bool connected = status->state == WIFI_SM_CONNECTED;
    char ip[IP_STR_LEN];
    const uint8_t *octet = (const uint8_t *)&status->ip;   // network order: first octet first
    snprintf(ip, sizeof ip, "%u.%u.%u.%u", octet[0], octet[1], octet[2], octet[3]);

    cJSON *doc = cJSON_CreateObject();
    cJSON_AddStringToObject(doc, "mode", wifi_sm_mode_name(status->mode));
    cJSON_AddStringToObject(doc, "state", wifi_sm_state_name(status->state));
    cJSON_AddBoolToObject(doc, "setup", status->setup);
    cJSON_AddBoolToObject(doc, KEY_WINDOW, window_open);
    add_string_or_null(doc, "ssid", status->ssid[0] ? status->ssid : NULL);
    add_string_or_null(doc, "ip", status->ip ? ip : NULL);
    cJSON_AddNumberToObject(doc, "clients", status->clients);
    if (connected) cJSON_AddNumberToObject(doc, "rssi", status->rssi);
    else cJSON_AddNullToObject(doc, "rssi");
    add_string_or_null(doc, "error", wifi_sm_error_name(status->last_error));
    return print(doc, out, cap);
}

bool rest_json_error(const char *code, const char *detail, char *out, size_t cap) {
    cJSON *doc = cJSON_CreateObject();
    cJSON_AddStringToObject(doc, "error", code);
    add_string_or_null(doc, "detail", detail);
    return print(doc, out, cap);
}

bool rest_json_ports(const port_mask_t *mask, char *out, size_t cap) {
    cJSON *doc = cJSON_CreateObject();
    cJSON *on = cJSON_AddArrayToObject(doc, KEY_ON);
    for (uint8_t i = 0; i < PORTS_COUNT; i++) cJSON_AddItemToArray(on, cJSON_CreateBool(port_mask_get(mask, i)));
    return print(doc, out, cap);
}

bool rest_json_policy(const port_power_on_policy_t ports[PORTS_COUNT], port_power_on_policy_t system, char *out,
                      size_t cap) {
    cJSON *doc = cJSON_CreateObject();
    cJSON_AddStringToObject(doc, KEY_SYSTEM, POLICY_NAMES[system]);
    cJSON *list = cJSON_AddArrayToObject(doc, KEY_PORTS);
    for (size_t i = 0; i < PORTS_COUNT; i++) cJSON_AddItemToArray(list, cJSON_CreateString(POLICY_NAMES[ports[i]]));
    return print(doc, out, cap);
}

// cJSON decodes "\u0000" into a NUL that would silently truncate the string holding it.
static cJSON *parse(const char *body, size_t len) {
    if (memchr(body, '\0', len) || memmem(body, len, JSON_NUL_ESCAPE, strlen(JSON_NUL_ESCAPE))) return NULL;
    return cJSON_ParseWithLength(body, len);
}

// Copies a string member into `out`. Absent is fine when optional; a wrong type or overflow is not.
static bool take_string(const cJSON *doc, const char *key, bool required, char *out, size_t cap) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(doc, key);
    if (item == NULL) return !required;
    if (!cJSON_IsString(item)) return false;
    size_t len = strlen(item->valuestring);
    if (len >= cap) return false;
    memcpy(out, item->valuestring, len + 1);
    return true;
}

// An optional (present = NULL: required) secret: exactly 64 hex digits.
static bool take_secret(const cJSON *doc, bool *present, uint8_t out[AUTH_SECRET_LEN]) {
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(doc, KEY_SECRET);
    if (present) *present = item != NULL;
    if (item == NULL) return present != NULL;
    return cJSON_IsString(item) && bytes_from_hex(item->valuestring, out, AUTH_SECRET_LEN);
}

static bool take_mode(const cJSON *doc, wifi_sm_mode_t *out) {
    char mode[sizeof "station"];
    if (!take_string(doc, "mode", true, mode, sizeof mode)) return false;
    const wifi_sm_mode_t settable[] = { WIFI_SM_MODE_STATION, WIFI_SM_MODE_AP };
    for (size_t i = 0; i < sizeof settable / sizeof settable[0]; i++) {
        if (strcmp(mode, wifi_sm_mode_name(settable[i])) == 0) {
            *out = settable[i];
            return true;
        }
    }
    return false;
}

static bool parse_policy(const cJSON *item, port_power_on_policy_t *out) {
    if (!cJSON_IsString(item)) return false;
    for (size_t i = 0; i < POLICY_COUNT; i++) {
        if (strcmp(item->valuestring, POLICY_NAMES[i]) == 0) {
            *out = (port_power_on_policy_t)i;
            return true;
        }
    }
    return false;
}

// The member `key` as an array of exactly PORTS_COUNT items.
static const cJSON *port_array(const cJSON *doc, const char *key) {
    const cJSON *list = cJSON_GetObjectItemCaseSensitive(doc, key);
    return cJSON_IsArray(list) && cJSON_GetArraySize(list) == PORTS_COUNT ? list : NULL;
}

static bool take_mask(const cJSON *doc, port_mask_t *out) {
    const cJSON *list = port_array(doc, KEY_ON);
    if (list == NULL) return false;
    *out = port_mask_zero();
    uint8_t i = 0;
    const cJSON *item;
    cJSON_ArrayForEach(item, list) {
        if (!cJSON_IsBool(item)) return false;
        port_mask_put(out, i++, cJSON_IsTrue(item));
    }
    return true;
}

static bool take_policies(const cJSON *doc, port_power_on_policy_t ports[PORTS_COUNT]) {
    const cJSON *list = port_array(doc, KEY_PORTS);
    if (list == NULL) return false;
    size_t i = 0;
    const cJSON *item;
    cJSON_ArrayForEach(item, list) {
        if (!parse_policy(item, &ports[i++])) return false;
    }
    return true;
}

bool rest_json_ports_put(const char *body, size_t len, port_mask_t *out) {
    cJSON *doc = parse(body, len);
    bool ok = cJSON_IsObject(doc) && take_mask(doc, out);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_port_put(const char *body, size_t len, bool *on) {
    cJSON *doc = parse(body, len);
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(doc, KEY_ON);
    bool ok = cJSON_IsObject(doc) && cJSON_IsBool(item);
    if (ok) *on = cJSON_IsTrue(item);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_policy_put(const char *body, size_t len, port_power_on_policy_t ports[PORTS_COUNT],
                          port_power_on_policy_t *system) {
    cJSON *doc = parse(body, len);
    bool ok = cJSON_IsObject(doc)
              && parse_policy(cJSON_GetObjectItemCaseSensitive(doc, KEY_SYSTEM), system)
              && take_policies(doc, ports);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_wifi_put(const char *body, size_t len, rest_wifi_put_t *out) {
    memset(out, 0, sizeof *out);
    cJSON *doc = parse(body, len);
    bool ok = cJSON_IsObject(doc)
              && take_mode(doc, &out->mode)
              && take_string(doc, "ssid", false, out->ssid, sizeof out->ssid)
              && take_string(doc, "psk", false, out->psk, sizeof out->psk)
              && take_secret(doc, &out->has_secret, out->secret);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_secret_put(const char *body, size_t len, uint8_t secret[AUTH_SECRET_LEN]) {
    cJSON *doc = parse(body, len);
    bool ok = cJSON_IsObject(doc) && take_secret(doc, NULL, secret);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_debug(const char *led, bool window_open, char *out, size_t cap) {
    cJSON *doc = cJSON_CreateObject();
    cJSON_AddStringToObject(doc, "led", led);
    cJSON_AddStringToObject(doc, KEY_WINDOW, window_open ? "open" : "closed");
    return print(doc, out, cap);
}

bool rest_json_debug_put(const char *body, size_t len, char *command, size_t cap) {
    cJSON *doc = parse(body, len);
    bool ok = cJSON_IsObject(doc) && take_string(doc, KEY_COMMAND, true, command, cap);
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_name_put(const char *body, size_t len, char *name, size_t cap) {
    cJSON *doc = parse(body, len);
    const cJSON *item = cJSON_IsObject(doc) ? cJSON_GetObjectItemCaseSensitive(doc, KEY_NAME) : NULL;
    bool ok = cJSON_IsNull(item);
    if (ok) name[0] = '\0';
    else ok = take_string(doc, KEY_NAME, true, name, cap) && name[0] != '\0';   // null clears, not ""
    cJSON_Delete(doc);
    return ok;
}

bool rest_json_counter(uint64_t counter, char *out, size_t cap) {
    int n = snprintf(out, cap, "{\"counter\":\"%" PRIu64 "\"}", counter);
    return n > 0 && (size_t)n < cap;
}
