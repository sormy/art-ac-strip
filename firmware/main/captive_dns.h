#pragma once

#include <stddef.h>
#include <stdint.h>

#include <esp_err.h>

// A DNS server that answers every A query with one IPv4 address, so a phone joining the network finds
// its captive-portal probe pointing at us and opens the setup page.

#define CAPTIVE_DNS_PORT 53
#define CAPTIVE_DNS_MAX  512   // a classic UDP DNS message

// Serve on `ip` (dotted quad), answering with it. Idempotent; a stop in progress is cancelled.
esp_err_t captive_dns_start(const char *ip);

// Stop serving; the task exits within a receive timeout. Idempotent.
void captive_dns_stop(void);

// The reply to one query: A/IN → `ip` (network byte order), any other type → no answer. 0 = drop it
// (malformed, not a standard query, or it won't fit in `cap`).
size_t captive_dns_reply(const uint8_t *query, size_t len, uint32_t ip, uint8_t *out, size_t cap);
