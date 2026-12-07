#pragma once

#include <esp_err.h>
#include <esp_http_server.h>
#include <sdkconfig.h>

#define REST_SSE_MAX_STREAMS  CONFIG_APP_REST_MAX_STREAMS
#define REST_SSE_KEEPALIVE_MS 15000

// Server-sent events for /v1/events: the current ports and policy on open, then each change. Debug
// builds add what `?include=` asks for: `debug` (the state on open and on change), `log` (the firmware
// log). Streams live on the httpd task only; everything else hops onto it with httpd_queue_work.

esp_err_t rest_sse_init(httpd_handle_t server);   // no streams; subscribes to api (+ debug), starts the keepalive
// ESP_ERR_NO_MEM when full, ESP_ERR_INVALID_ARG for an include this build doesn't serve; both without replying.
esp_err_t rest_sse_open(httpd_req_t *r);
void      rest_sse_closed(int fd);                // the server is closing fd
