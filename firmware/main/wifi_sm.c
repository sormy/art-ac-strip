#include "wifi_sm.h"

#include <string.h>

#define BACKOFF_GROWTH 2   // doubles per failed attempt

static wifi_sm_actions_t none(void) { return (wifi_sm_actions_t){0}; }

static wifi_sm_ap_t desired_ap(const wifi_sm_t *s) {
    if (s->window || (s->auto_setup && s->mode == WIFI_SM_MODE_NONE)) return WIFI_SM_AP_SETUP;
    return s->mode == WIFI_SM_MODE_AP ? WIFI_SM_AP_SAVED : WIFI_SM_AP_OFF;
}

static wifi_sm_actions_t sync_ap(wifi_sm_t *s, wifi_sm_actions_t a) {
    wifi_sm_ap_t want = desired_ap(s);
    if (want != s->ap) {
        s->ap = want;
        a.set_ap = true;
        a.ap = want;
    }
    return a;
}

// Back to whatever the saved mode says.
static wifi_sm_actions_t resume_saved(wifi_sm_t *s, wifi_sm_actions_t a) {
    s->trial = false;
    s->trial_failures = 0;
    switch (s->mode) {
    case WIFI_SM_MODE_STATION:
        s->state = WIFI_SM_JOINING;
        a.connect = WIFI_SM_CREDS_SAVED;
        break;
    case WIFI_SM_MODE_AP:
        s->state = WIFI_SM_SERVING;
        break;
    default:
        s->state = WIFI_SM_IDLE;
        break;
    }
    return sync_ap(s, a);
}

wifi_sm_actions_t wifi_sm_start(wifi_sm_t *s, wifi_sm_mode_t saved, bool auto_setup) {
    memset(s, 0, sizeof *s);
    s->mode = saved;
    s->auto_setup = auto_setup;
    s->backoff_ms = WIFI_SM_BACKOFF_MIN_MS;
    return resume_saved(s, none());
}

wifi_sm_actions_t wifi_sm_window(wifi_sm_t *s, bool open) {
    s->window = open;
    return sync_ap(s, none());
}

wifi_sm_actions_t wifi_sm_join(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    s->trial = true;
    s->trial_failures = 0;
    s->trial_error = WIFI_SM_ERR_NONE;
    s->last_error = WIFI_SM_ERR_NONE;
    s->state = WIFI_SM_JOINING;
    a.disconnect = true;
    a.connect = WIFI_SM_CREDS_TRIAL;
    return a;
}

wifi_sm_actions_t wifi_sm_ap_saved(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    s->mode = WIFI_SM_MODE_AP;
    s->last_error = WIFI_SM_ERR_NONE;
    a.disconnect = true;
    a.close_window = true;
    a = resume_saved(s, a);
    if (s->ap == WIFI_SM_AP_SAVED && !a.set_ap) {   // already serving: re-apply the new config
        a.set_ap = true;
        a.ap = WIFI_SM_AP_SAVED;
    }
    return a;
}

wifi_sm_actions_t wifi_sm_forget(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    s->mode = WIFI_SM_MODE_NONE;
    s->last_error = WIFI_SM_ERR_NONE;
    a.disconnect = true;
    return resume_saved(s, a);
}

wifi_sm_actions_t wifi_sm_got_ip(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    s->state = WIFI_SM_CONNECTED;
    s->backoff_ms = WIFI_SM_BACKOFF_MIN_MS;
    if (!s->trial) return a;   // the saved network back after a failed trial: its error still stands
    s->last_error = WIFI_SM_ERR_NONE;
    s->trial = false;
    s->mode = WIFI_SM_MODE_STATION;
    a.save_trial = true;
    a.close_window = true;
    return sync_ap(s, a);
}

// A router that turned a bad password away may just stop answering the retries; keep what it said.
static wifi_sm_error_t more_telling(wifi_sm_error_t kept, wifi_sm_error_t latest) {
    return kept == WIFI_SM_ERR_NONE || kept == WIFI_SM_ERR_OTHER ? latest : kept;
}

wifi_sm_actions_t wifi_sm_disconnected(wifi_sm_t *s, wifi_sm_error_t reason) {
    wifi_sm_actions_t a = none();
    if (reason == WIFI_SM_ERR_NONE) return a;
    if (s->trial) {
        s->trial_error = more_telling(s->trial_error, reason);
        if (++s->trial_failures < WIFI_SM_TRIAL_ATTEMPTS) {
            a.connect = WIFI_SM_CREDS_TRIAL;
            return a;
        }
        s->last_error = s->trial_error;
        return resume_saved(s, a);
    }
    if (s->mode != WIFI_SM_MODE_STATION) return a;
    s->state = WIFI_SM_RETRYING;
    a.retry_in_ms = s->backoff_ms;
    uint32_t next = s->backoff_ms * BACKOFF_GROWTH;
    s->backoff_ms = next > WIFI_SM_BACKOFF_MAX_MS ? WIFI_SM_BACKOFF_MAX_MS : next;
    return a;
}

wifi_sm_actions_t wifi_sm_retry_due(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    if (s->state != WIFI_SM_RETRYING) return a;   // a stale timer
    s->state = WIFI_SM_JOINING;
    a.connect = WIFI_SM_CREDS_SAVED;
    return a;
}

wifi_sm_actions_t wifi_sm_save_failed(wifi_sm_t *s) {
    wifi_sm_actions_t a = none();
    s->mode = WIFI_SM_MODE_NONE;   // the store may hold a half-written record; don't trust it
    s->last_error = WIFI_SM_ERR_STORAGE;
    a.disconnect = true;
    a.erase_saved = true;
    return resume_saved(s, a);
}

const char *wifi_sm_mode_name(wifi_sm_mode_t mode) {
    switch (mode) {
    case WIFI_SM_MODE_NONE:    return "none";
    case WIFI_SM_MODE_STATION: return "station";
    case WIFI_SM_MODE_AP:      return "ap";
    default:                   return "unknown";
    }
}

const char *wifi_sm_state_name(wifi_sm_state_t state) {
    switch (state) {
    case WIFI_SM_IDLE:      return "idle";
    case WIFI_SM_JOINING:   return "joining";
    case WIFI_SM_CONNECTED: return "connected";
    case WIFI_SM_RETRYING:  return "retrying";
    case WIFI_SM_SERVING:   return "serving";
    default:                return "unknown";
    }
}

const char *wifi_sm_error_name(wifi_sm_error_t err) {
    switch (err) {
    case WIFI_SM_ERR_AUTH:    return "auth_failed";
    case WIFI_SM_ERR_NO_AP:   return "ssid_not_found";
    case WIFI_SM_ERR_OTHER:   return "join_failed";
    case WIFI_SM_ERR_STORAGE: return "storage_failed";
    default:                  return NULL;
    }
}
