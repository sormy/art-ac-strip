#pragma once

#include <stdbool.h>
#include <stdint.h>

// Pure Wi-Fi policy: which network the strip runs or joins, when to save settings, how to back off.
// wifi.c feeds it events and carries out the actions it returns. Authorization is the caller's job.

#define WIFI_SM_TRIAL_ATTEMPTS  3
#define WIFI_SM_BACKOFF_MIN_MS  1000u
#define WIFI_SM_BACKOFF_MAX_MS  60000u

typedef enum {
    WIFI_SM_MODE_NONE = 0,
    WIFI_SM_MODE_STATION,   // joins a network
    WIFI_SM_MODE_AP,        // runs its own network
} wifi_sm_mode_t;

typedef enum {
    WIFI_SM_IDLE = 0,    // nothing on Wi-Fi
    WIFI_SM_JOINING,
    WIFI_SM_CONNECTED,   // holds a DHCP lease
    WIFI_SM_RETRYING,    // saved network lost; waiting out the backoff
    WIFI_SM_SERVING,     // running the saved AP
} wifi_sm_state_t;

typedef enum {
    WIFI_SM_ERR_NONE = 0,   // as a disconnect reason: we left on purpose, so it's ignored
    WIFI_SM_ERR_AUTH,       // wrong password
    WIFI_SM_ERR_NO_AP,      // network not found
    WIFI_SM_ERR_OTHER,      // timeout, DHCP, radio
    WIFI_SM_ERR_STORAGE,    // joined, but saving the settings failed
} wifi_sm_error_t;

typedef enum {
    WIFI_SM_CREDS_NONE = 0,
    WIFI_SM_CREDS_SAVED,
    WIFI_SM_CREDS_TRIAL,    // staged by the caller, saved only once they get a lease
} wifi_sm_creds_t;

typedef enum {
    WIFI_SM_AP_OFF = 0,
    WIFI_SM_AP_SETUP,   // the setup network, named after the device
    WIFI_SM_AP_SAVED,   // the configured AP
} wifi_sm_ap_t;

typedef struct {
    bool            set_ap;         // switch the AP to `ap`
    wifi_sm_ap_t    ap;
    bool            disconnect;     // before any connect
    wifi_sm_creds_t connect;
    bool            save_trial;     // the trial network becomes the saved station
    bool            erase_saved;
    bool            close_window;
    uint32_t        retry_in_ms;    // 0 = no retry scheduled
} wifi_sm_actions_t;

typedef struct {
    wifi_sm_mode_t  mode;          // saved
    wifi_sm_state_t state;
    wifi_sm_error_t last_error;
    wifi_sm_ap_t    ap;            // what's up now
    bool            window;
    bool            auto_setup;    // test hook: keep the setup network up while nothing is saved
    bool            trial;
    uint8_t         trial_failures;
    wifi_sm_error_t trial_error;   // the most telling reason its attempts gave
    uint32_t        backoff_ms;
} wifi_sm_t;

// Boot into the saved mode. auto_setup raises the setup network whenever the mode is none, with no
// window (debug builds only).
wifi_sm_actions_t wifi_sm_start(wifi_sm_t *s, wifi_sm_mode_t saved, bool auto_setup);

wifi_sm_actions_t wifi_sm_window(wifi_sm_t *s, bool open);

wifi_sm_actions_t wifi_sm_join(wifi_sm_t *s);       // try staged station credentials
wifi_sm_actions_t wifi_sm_ap_saved(wifi_sm_t *s);   // the caller saved a new AP config
wifi_sm_actions_t wifi_sm_forget(wifi_sm_t *s);     // the caller erased the saved settings

wifi_sm_actions_t wifi_sm_got_ip(wifi_sm_t *s);
wifi_sm_actions_t wifi_sm_disconnected(wifi_sm_t *s, wifi_sm_error_t reason);
wifi_sm_actions_t wifi_sm_retry_due(wifi_sm_t *s);
wifi_sm_actions_t wifi_sm_save_failed(wifi_sm_t *s);

const char *wifi_sm_mode_name(wifi_sm_mode_t mode);      // stable tokens for the API
const char *wifi_sm_state_name(wifi_sm_state_t state);
const char *wifi_sm_error_name(wifi_sm_error_t err);     // NULL for none
