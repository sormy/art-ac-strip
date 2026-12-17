#ifndef _ESP_HTTP_SERVER_H_
#define _ESP_HTTP_SERVER_H_

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#include "esp_err.h"

typedef void *httpd_handle_t;
typedef enum { HTTP_DELETE = 0, HTTP_GET = 1, HTTP_POST = 3, HTTP_PUT = 4 } httpd_method_t;

typedef struct httpd_req {
    httpd_handle_t handle;
    int            method;
    char           uri[64];
    int            fd;   // stub only: the connection's socket
    size_t         content_len;
    void          *user_ctx;
} httpd_req_t;

typedef struct {
    const char    *uri;
    httpd_method_t method;
    esp_err_t    (*handler)(httpd_req_t *r);
    void          *user_ctx;
} httpd_uri_t;

typedef enum { HTTPD_404_NOT_FOUND = 404 } httpd_err_code_t;
typedef esp_err_t (*httpd_err_handler_func_t)(httpd_req_t *r, httpd_err_code_t err);
#define HTTPD_RESP_USE_STRLEN -1

typedef void (*httpd_close_func_t)(httpd_handle_t hd, int sockfd);
typedef void (*httpd_work_fn_t)(void *arg);

typedef bool (*httpd_uri_match_func_t)(const char *uri_template, const char *uri_to_match, size_t match_upto);

typedef struct {
    uint16_t               server_port;
    uint16_t               max_uri_handlers;
    size_t                 stack_size;
    bool                   lru_purge_enable;
    httpd_uri_match_func_t uri_match_fn;   // NULL = exact match
    httpd_close_func_t     close_fn;
} httpd_config_t;

#define HTTPD_DEFAULT_CONFIG() { .server_port = 80, .max_uri_handlers = 8, .lru_purge_enable = false }

bool httpd_uri_match_wildcard(const char *uri_template, const char *uri_to_match, size_t match_upto);

#define STUB_HTTPD_BODY_MAX 512
#define HTTPD_SOCK_ERR_TIMEOUT -3

extern esp_err_t g_stub_httpd_start_err;
extern esp_err_t g_stub_httpd_register_err;
extern int       g_stub_httpd_recv_err;     // nonzero: httpd_req_recv returns it
extern int       g_stub_httpd_recv_timeouts;   // httpd_req_recv times out this many times first
extern char      g_stub_httpd_status[32];
extern char      g_stub_httpd_type[32];
extern char      g_stub_httpd_body[STUB_HTTPD_BODY_MAX];
extern char      g_stub_httpd_location[64];   // the Location header sent, "" for none

extern int       g_stub_httpd_local_family;   // AF_INET, AF_INET6 (v4-mapped), or other
extern uint32_t  g_stub_httpd_local_ip;       // network order
extern int       g_stub_httpd_sockname_err;   // nonzero: getsockname fails
extern int       g_stub_httpd_last_fd;        // the socket of the latest request
extern int       g_stub_httpd_dead_fd;        // sends to it fail
extern int       g_stub_httpd_send_err;       // nonzero: httpd_send returns it
extern esp_err_t g_stub_httpd_queue_err;
extern int       g_stub_httpd_closed_fd;      // the latest httpd_sess_trigger_close

const char *stub_httpd_sent(int fd);   // everything sent raw on fd
void        stub_httpd_client_gone(int fd);

void stub_httpd_reset(void);
// A request header for the following requests (value NULL removes it); reset clears them all.
void stub_httpd_header(const char *name, const char *value);
// Routes a request to the registered handler; returns its result (ESP_ERR_NOT_FOUND if unrouted).
esp_err_t stub_httpd_request(httpd_method_t method, const char *uri, const char *body);
esp_err_t stub_httpd_request_len(httpd_method_t method, const char *uri, const char *body, size_t len);   // body may hold NULs

esp_err_t httpd_start(httpd_handle_t *handle, const httpd_config_t *config);
esp_err_t httpd_register_uri_handler(httpd_handle_t handle, const httpd_uri_t *uri);
esp_err_t httpd_register_err_handler(httpd_handle_t handle, httpd_err_code_t error, httpd_err_handler_func_t fn);
esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t error, const char *msg);
esp_err_t httpd_resp_set_hdr(httpd_req_t *r, const char *field, const char *value);
int       httpd_req_to_sockfd(httpd_req_t *r);
int       httpd_send(httpd_req_t *r, const char *buf, size_t buf_len);
int       httpd_socket_send(httpd_handle_t hd, int sockfd, const char *buf, size_t buf_len, int flags);
esp_err_t httpd_queue_work(httpd_handle_t hd, httpd_work_fn_t work, void *arg);
esp_err_t httpd_sess_trigger_close(httpd_handle_t hd, int sockfd);
int       httpd_req_recv(httpd_req_t *r, char *buf, size_t buf_len);
#define ESP_ERR_HTTPD_RESULT_TRUNC 0xb003
esp_err_t httpd_req_get_url_query_str(httpd_req_t *r, char *buf, size_t buf_len);
esp_err_t httpd_query_key_value(const char *qry, const char *key, char *val, size_t val_size);
esp_err_t httpd_req_get_hdr_value_str(httpd_req_t *r, const char *field, char *val, size_t val_size);
esp_err_t httpd_resp_set_status(httpd_req_t *r, const char *status);
esp_err_t httpd_resp_set_type(httpd_req_t *r, const char *type);
esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t buf_len);

#endif
