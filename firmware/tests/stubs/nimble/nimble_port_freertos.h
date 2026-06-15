#ifndef _NIMBLE_PORT_FREERTOS_H_
#define _NIMBLE_PORT_FREERTOS_H_

typedef void (*nimble_host_task_t)(void *);
void nimble_port_freertos_init(nimble_host_task_t fn);

#endif
