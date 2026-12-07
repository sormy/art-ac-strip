#pragma once

#include <esp_err.h>

#include "ports_sm.h"

#define REST_BODY_BASE     256
#define REST_BODY_PER_PORT 16   // a policy entry, with room for whitespace
#define REST_BODY_MAX      (REST_BODY_BASE + REST_BODY_PER_PORT * PORTS_COUNT)   // above: 413

// HTTP server on WIFI_HTTP_PORT: /v1/info, /v1/wifi, /v1/ports, /v1/policy, /v1/events.
esp_err_t rest_init(const char *device_id);
