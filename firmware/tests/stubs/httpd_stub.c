#include <netinet/in.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>

#include "esp_http_server.h"

#define MAX_ROUTES 24
#define RECV_CHUNK 7   // small, so handlers must loop over partial reads
#define FD_BASE    1000   // well clear of real descriptors: close_fn closes these
#define STUB_FDS   16
#define SENT_MAX   2048
#define WIFI_IP     0x0a01a8c0u   // 192.168.1.10

esp_err_t g_stub_httpd_start_err, g_stub_httpd_register_err;
int       g_stub_httpd_recv_err;
char      g_stub_httpd_status[32];
char      g_stub_httpd_type[32];
char      g_stub_httpd_body[STUB_HTTPD_BODY_MAX];
char      g_stub_httpd_location[64];
int       g_stub_httpd_local_family;
uint32_t  g_stub_httpd_local_ip;
int       g_stub_httpd_sockname_err;
int       g_stub_httpd_last_fd;
int       g_stub_httpd_dead_fd;
int       g_stub_httpd_send_err;
esp_err_t g_stub_httpd_queue_err;
int       g_stub_httpd_closed_fd;

static httpd_close_func_t s_close;
static int                s_next_fd;
static char               s_sent[STUB_FDS][SENT_MAX];

#define MAX_HEADERS 4
#define HEADER_MAX  80

static char s_header_names[MAX_HEADERS][HEADER_MAX];
static char s_header_values[MAX_HEADERS][HEADER_MAX];

static httpd_uri_t            s_routes[MAX_ROUTES];
static httpd_uri_match_func_t s_match;
static httpd_err_handler_func_t s_not_found;
static int         s_route_count;
static const char *s_body;
static size_t      s_body_len;
static size_t      s_body_pos;

void stub_httpd_reset(void) {
    g_stub_httpd_start_err = g_stub_httpd_register_err = ESP_OK;
    g_stub_httpd_recv_err = 0;
    g_stub_httpd_recv_timeouts = 0;
    g_stub_httpd_local_family = AF_INET;
    g_stub_httpd_local_ip = WIFI_IP;
    g_stub_httpd_sockname_err = 0;
    g_stub_httpd_last_fd = g_stub_httpd_dead_fd = g_stub_httpd_closed_fd = -1;
    g_stub_httpd_send_err = 0;
    g_stub_httpd_queue_err = ESP_OK;
    s_close = NULL;
    s_next_fd = FD_BASE;
    memset(s_sent, 0, sizeof s_sent);
    s_route_count = 0;
    s_match = NULL;
    s_not_found = NULL;
    memset(s_header_names, 0, sizeof s_header_names);
}

void stub_httpd_header(const char *name, const char *value) {
    int slot = -1;
    for (int i = 0; i < MAX_HEADERS; i++) {
        if (strcmp(s_header_names[i], name) == 0) slot = i;
        else if (slot < 0 && s_header_names[i][0] == '\0') slot = i;
    }
    if (slot < 0) return;
    if (value == NULL) {
        s_header_names[slot][0] = '\0';
        return;
    }
    strncpy(s_header_names[slot], name, HEADER_MAX - 1);
    strncpy(s_header_values[slot], value, HEADER_MAX - 1);
}

esp_err_t httpd_req_get_hdr_value_str(httpd_req_t *r, const char *field, char *val, size_t val_size) {
    (void)r;
    for (int i = 0; i < MAX_HEADERS; i++) {
        if (s_header_names[i][0] == '\0' || strcasecmp(s_header_names[i], field) != 0) continue;
        size_t len = strlen(s_header_values[i]);
        size_t n = len < val_size - 1 ? len : val_size - 1;
        memcpy(val, s_header_values[i], n);
        val[n] = '\0';
        return len < val_size ? ESP_OK : ESP_FAIL;   // IDF: ESP_ERR_HTTPD_RESULT_TRUNC
    }
    return ESP_ERR_NOT_FOUND;
}

bool httpd_uri_match_wildcard(const char *tpl, const char *uri, size_t len) {   // trailing '*' only
    size_t prefix = strlen(tpl);
    if (prefix > 0 && tpl[prefix - 1] == '*') return len >= prefix - 1 && strncmp(tpl, uri, prefix - 1) == 0;
    return strlen(tpl) == len && strncmp(tpl, uri, len) == 0;
}

esp_err_t httpd_start(httpd_handle_t *handle, const httpd_config_t *config) {
    s_match = config->uri_match_fn;
    s_close = config->close_fn;
    *handle = (httpd_handle_t)1;
    return g_stub_httpd_start_err;
}

esp_err_t httpd_register_uri_handler(httpd_handle_t handle, const httpd_uri_t *uri) {
    (void)handle;
    if (g_stub_httpd_register_err != ESP_OK) return g_stub_httpd_register_err;
    if (s_route_count == MAX_ROUTES) return ESP_ERR_NO_MEM;
    s_routes[s_route_count++] = *uri;
    return ESP_OK;
}

esp_err_t httpd_register_err_handler(httpd_handle_t handle, httpd_err_code_t error, httpd_err_handler_func_t fn) {
    (void)handle;
    if (error == HTTPD_404_NOT_FOUND) s_not_found = fn;
    return ESP_OK;
}

esp_err_t stub_httpd_request(httpd_method_t method, const char *uri, const char *body) {
    return stub_httpd_request_len(method, uri, body ? body : "", body ? strlen(body) : 0);
}

esp_err_t stub_httpd_request_len(httpd_method_t method, const char *uri, const char *body, size_t len) {
    g_stub_httpd_status[0] = g_stub_httpd_type[0] = g_stub_httpd_body[0] = g_stub_httpd_location[0] = '\0';
    s_body = body;
    s_body_len = len;
    s_body_pos = 0;
    httpd_req_t r = { .method = method, .content_len = len, .fd = s_next_fd++ };
    g_stub_httpd_last_fd = r.fd;
    strncpy(r.uri, uri, sizeof r.uri - 1);
    size_t path = strcspn(uri, "?");   // routes match the path; the query is the handler's
    for (int i = 0; i < s_route_count; i++) {
        const char *tpl = s_routes[i].uri;
        bool hit = s_match ? s_match(tpl, uri, path) : strlen(tpl) == path && strncmp(tpl, uri, path) == 0;
        if (s_routes[i].method == method && hit) return s_routes[i].handler(&r);
    }
    return s_not_found ? s_not_found(&r, HTTPD_404_NOT_FOUND) : ESP_ERR_NOT_FOUND;
}

int httpd_req_to_sockfd(httpd_req_t *r) { return r->fd; }

esp_err_t httpd_req_get_url_query_str(httpd_req_t *r, char *buf, size_t buf_len) {
    const char *q = strchr(r->uri, '?');
    if (q == NULL) return ESP_ERR_NOT_FOUND;
    if (strlen(q + 1) >= buf_len) return ESP_ERR_HTTPD_RESULT_TRUNC;
    strcpy(buf, q + 1);
    return ESP_OK;
}

esp_err_t httpd_query_key_value(const char *qry, const char *key, char *val, size_t val_size) {
    size_t key_len = strlen(key);
    for (const char *p = qry; p != NULL; p = strchr(p, '&') ? strchr(p, '&') + 1 : NULL) {
        size_t pair = strcspn(p, "&");
        if (pair <= key_len || strncmp(p, key, key_len) != 0 || p[key_len] != '=') continue;
        size_t len = pair - key_len - 1;
        if (len >= val_size) return ESP_ERR_HTTPD_RESULT_TRUNC;
        memcpy(val, p + key_len + 1, len);
        val[len] = '\0';
        return ESP_OK;
    }
    return ESP_ERR_NOT_FOUND;
}

static char *sent(int fd) { return s_sent[(fd - FD_BASE) % STUB_FDS]; }

const char *stub_httpd_sent(int fd) { return sent(fd); }

static int append(int fd, const char *buf, size_t len) {
    char *out = sent(fd);
    size_t used = strlen(out);
    if (used + len >= SENT_MAX) return -1;
    memcpy(out + used, buf, len);
    return (int)len;
}

int httpd_send(httpd_req_t *r, const char *buf, size_t len) {
    return g_stub_httpd_send_err ? g_stub_httpd_send_err : append(r->fd, buf, len);
}

int httpd_socket_send(httpd_handle_t hd, int fd, const char *buf, size_t len, int flags) {
    (void)hd; (void)flags;
    return fd == g_stub_httpd_dead_fd ? -1 : append(fd, buf, len);
}

esp_err_t httpd_queue_work(httpd_handle_t hd, httpd_work_fn_t work, void *arg) {
    (void)hd;
    if (g_stub_httpd_queue_err != ESP_OK) return g_stub_httpd_queue_err;
    work(arg);   // the httpd task, synchronously
    return ESP_OK;
}

void stub_httpd_client_gone(int fd) {
    if (s_close) s_close((httpd_handle_t)1, fd);
}

esp_err_t httpd_sess_trigger_close(httpd_handle_t hd, int fd) {
    (void)hd;
    g_stub_httpd_closed_fd = fd;
    stub_httpd_client_gone(fd);
    return ESP_OK;
}

int getsockname(int fd, struct sockaddr *restrict addr, socklen_t *restrict len) {
    if (fd < FD_BASE || g_stub_httpd_sockname_err) return -1;
    memset(addr, 0, *len);
    addr->sa_family = (sa_family_t)g_stub_httpd_local_family;
    if (g_stub_httpd_local_family == AF_INET) {
        ((struct sockaddr_in *)addr)->sin_addr.s_addr = g_stub_httpd_local_ip;
    } else if (g_stub_httpd_local_family == AF_INET6) {
        uint8_t *v6 = ((struct sockaddr_in6 *)addr)->sin6_addr.s6_addr;
        v6[10] = v6[11] = 0xff;
        memcpy(&v6[12], &g_stub_httpd_local_ip, sizeof g_stub_httpd_local_ip);
    }
    return 0;
}

int g_stub_httpd_recv_timeouts;

int httpd_req_recv(httpd_req_t *r, char *buf, size_t buf_len) {
    (void)r;
    if (g_stub_httpd_recv_err) return g_stub_httpd_recv_err;
    if (g_stub_httpd_recv_timeouts > 0) {
        g_stub_httpd_recv_timeouts--;
        return HTTPD_SOCK_ERR_TIMEOUT;
    }
    size_t left = s_body_len - s_body_pos;
    size_t n = buf_len < left ? buf_len : left;
    if (n > RECV_CHUNK) n = RECV_CHUNK;
    memcpy(buf, s_body + s_body_pos, n);
    s_body_pos += n;
    return (int)n;
}

esp_err_t httpd_resp_set_status(httpd_req_t *r, const char *status) {
    (void)r;
    strncpy(g_stub_httpd_status, status, sizeof g_stub_httpd_status - 1);
    return ESP_OK;
}

esp_err_t httpd_resp_set_type(httpd_req_t *r, const char *type) {
    (void)r;
    strncpy(g_stub_httpd_type, type, sizeof g_stub_httpd_type - 1);
    return ESP_OK;
}

esp_err_t httpd_resp_set_hdr(httpd_req_t *r, const char *field, const char *value) {
    (void)r;
    if (strcasecmp(field, "Location") == 0) strncpy(g_stub_httpd_location, value, sizeof g_stub_httpd_location - 1);
    return ESP_OK;
}

esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t error, const char *msg) {
    (void)msg;
    if (error == HTTPD_404_NOT_FOUND) httpd_resp_set_status(r, "404 Not Found");
    return httpd_resp_send(r, "", 0);
}

esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t buf_len) {
    (void)r;
    if (buf_len == HTTPD_RESP_USE_STRLEN) buf_len = (ssize_t)strlen(buf);
    size_t n = (size_t)buf_len < sizeof g_stub_httpd_body - 1 ? (size_t)buf_len : sizeof g_stub_httpd_body - 1;
    memcpy(g_stub_httpd_body, buf, n);
    g_stub_httpd_body[n] = '\0';
    return ESP_OK;
}
