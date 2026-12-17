#include "captive_dns.h"

#include <stdbool.h>
#include <string.h>
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#define HEADER_LEN      12
#define QUESTION_TAIL   4      // QTYPE + QCLASS
#define LABEL_MAX       63
#define FLAG_QR         0x80   // flags byte 2: response
#define OPCODE_MASK     0x78   // flags byte 2: 0 = standard query
#define FLAG_AA         0x04   // flags byte 2: authoritative
#define FLAG_RD         0x01   // flags byte 2: recursion desired, echoed
#define TYPE_A          1
#define CLASS_IN        1
#define NAME_POINTER    0xc00c // the answer names the question, at offset 12
#define TTL_SEC         60
#define IPV4_LEN        4
#define ANSWER_LEN      (2 + 2 + 2 + 4 + 2 + IPV4_LEN)
#define RECV_TIMEOUT_MS 1000   // how soon a stop is noticed
#define TASK_STACK      3072
#define TASK_PRIO       4

static const char *TAG = "captive_dns";

static portMUX_TYPE  s_mux = portMUX_INITIALIZER_UNLOCKED;
static TaskHandle_t  s_task;
static volatile bool s_stop;
static uint32_t      s_ip;

static uint16_t get16(const uint8_t *p) { return (uint16_t)(p[0] << 8 | p[1]); }

static uint8_t *put16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v >> 8);
    p[1] = (uint8_t)v;
    return p + 2;
}

// Length of the question name at `p` (labels plus the root), or 0 if it runs past `end` or is malformed.
static size_t name_len(const uint8_t *p, const uint8_t *end) {
    const uint8_t *start = p;
    while (p < end && *p != 0) {
        if (*p > LABEL_MAX) return 0;   // a pointer or a reserved form: queries don't use them
        p += 1 + *p;
    }
    return p < end ? (size_t)(p + 1 - start) : 0;
}

size_t captive_dns_reply(const uint8_t *query, size_t len, uint32_t ip, uint8_t *out, size_t cap) {
    if (len < HEADER_LEN || query[2] & FLAG_QR || query[2] & OPCODE_MASK || get16(&query[4]) != 1) return 0;
    size_t name = name_len(&query[HEADER_LEN], query + len);
    if (name == 0 || HEADER_LEN + name + QUESTION_TAIL > len) return 0;
    const uint8_t *tail = &query[HEADER_LEN + name];
    bool answer = get16(tail) == TYPE_A && get16(tail + 2) == CLASS_IN;
    size_t question = name + QUESTION_TAIL;
    size_t total = HEADER_LEN + question + (answer ? ANSWER_LEN : 0);
    if (total > cap) return 0;
    out[0] = query[0];   // id
    out[1] = query[1];
    out[2] = FLAG_QR | FLAG_AA | (query[2] & FLAG_RD);
    out[3] = 0;          // no recursion available, NOERROR
    uint8_t *p = put16(put16(put16(put16(&out[4], 1), answer ? 1 : 0), 0), 0);
    memcpy(p, &query[HEADER_LEN], question);   // trailing records (EDNS) are dropped
    p += question;
    if (answer) {
        p = put16(put16(put16(p, NAME_POINTER), TYPE_A), CLASS_IN);
        p = put16(put16(p, TTL_SEC >> 16), TTL_SEC & 0xffff);
        p = put16(p, IPV4_LEN);
        memcpy(p, &ip, IPV4_LEN);
    }
    return total;
}

static int open_socket(uint32_t ip) {
    int fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) return -1;
    struct sockaddr_in addr = { .sin_family = AF_INET, .sin_port = htons(CAPTIVE_DNS_PORT) };
    addr.sin_addr.s_addr = ip;
    struct timeval timeout = { .tv_sec = 0, .tv_usec = RECV_TIMEOUT_MS * 1000 };
    if (setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof timeout) != 0 ||
        bind(fd, (struct sockaddr *)&addr, sizeof addr) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

// Answer until stopped. false when the socket couldn't be opened.
static bool answer_until_stopped(void) {
    int fd = open_socket(s_ip);
    if (fd < 0) {
        ESP_LOGE(TAG, "can't serve on port %d", CAPTIVE_DNS_PORT);
        return false;
    }
    ESP_LOGI(TAG, "answering every name");
    uint8_t query[CAPTIVE_DNS_MAX], reply[CAPTIVE_DNS_MAX];
    while (!s_stop) {
        struct sockaddr_in peer;
        socklen_t peer_len = sizeof peer;
        ssize_t n = recvfrom(fd, query, sizeof query, 0, (struct sockaddr *)&peer, &peer_len);
        if (n <= 0) continue;   // the receive timeout: look at s_stop again
        size_t out = captive_dns_reply(query, (size_t)n, s_ip, reply, sizeof reply);
        if (out == 0) ESP_LOGW(TAG, "dropped a %d-byte message that isn't a query", (int)n);
        else sendto(fd, reply, out, 0, (struct sockaddr *)&peer, peer_len);
    }
    close(fd);   // before giving up the task, so a fresh one can bind the port
    return true;
}

static void serve(void *arg) {
    (void)arg;
    bool again;
    do {
        bool opened = answer_until_stopped();
        portENTER_CRITICAL(&s_mux);
        again = opened && !s_stop;   // a start since the stop: keep serving
        if (!again) s_task = NULL;
        portEXIT_CRITICAL(&s_mux);
    } while (again);
    ESP_LOGI(TAG, "stopped");
    vTaskDelete(NULL);
}

esp_err_t captive_dns_start(const char *ip) {
    portENTER_CRITICAL(&s_mux);
    bool running = s_task != NULL;
    s_stop = false;
    portEXIT_CRITICAL(&s_mux);
    if (running) return ESP_OK;
    struct in_addr addr;
    if (inet_aton(ip, &addr) == 0) return ESP_ERR_INVALID_ARG;
    s_ip = addr.s_addr;
    TaskHandle_t task;
    if (xTaskCreate(serve, "captive_dns", TASK_STACK, NULL, TASK_PRIO, &task) != pdPASS) return ESP_ERR_NO_MEM;
    portENTER_CRITICAL(&s_mux);
    s_task = task;
    portEXIT_CRITICAL(&s_mux);
    return ESP_OK;
}

void captive_dns_stop(void) {
    s_stop = true;
}
