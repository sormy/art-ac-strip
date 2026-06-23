#ifndef _NIMBLE_NPL_H_
#define _NIMBLE_NPL_H_

// Host-test shim for the NimBLE OS abstraction. The stub runs a queued event synchronously on put,
// so a deferred push is observable inline in tests.

struct ble_npl_event;
typedef void ble_npl_event_fn(struct ble_npl_event *ev);

struct ble_npl_event {
    ble_npl_event_fn *fn;
    void             *arg;
};

struct ble_npl_eventq { int unused; };

void  ble_npl_event_init(struct ble_npl_event *ev, ble_npl_event_fn *fn, void *arg);
void *ble_npl_event_get_arg(struct ble_npl_event *ev);
void  ble_npl_eventq_put(struct ble_npl_eventq *q, struct ble_npl_event *ev);

#endif
