#ifndef _NIMBLE_PORT_H_
#define _NIMBLE_PORT_H_

#include "esp_err.h"

#include "nimble/nimble_npl.h"

extern int g_stub_nimble_init_calls;
esp_err_t nimble_port_init(void);
void      nimble_port_run(void);
int       nimble_port_freertos_deinit(void);
struct ble_npl_eventq *nimble_port_get_dflt_eventq(void);

#endif
