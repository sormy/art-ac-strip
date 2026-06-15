#include <setjmp.h>
#include <stdint.h>

#include "esp_err.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

TaskFunction_t g_stub_last_task_fn      = 0;
void          *g_stub_last_task_arg     = 0;
int            g_stub_vtaskdelay_max    = 0;
int            g_stub_vtaskdelay_count  = 0;
jmp_buf        g_stub_task_jmpbuf;

uint64_t  g_stub_gpio_high_mask         = 0;
uint64_t  g_stub_gpio_write_mask        = 0;
esp_err_t g_stub_gpio_set_level_err     = 0;

int       g_stub_xtaskcreate_fail       = 0;

uint8_t   g_stub_mac[6]                 = {0};
esp_err_t g_stub_read_mac_err           = 0;

esp_err_t g_stub_ledc_timer_config_err   = 0;
esp_err_t g_stub_ledc_channel_config_err = 0;
esp_err_t g_stub_ledc_set_duty_err       = 0;
uint32_t  g_stub_ledc_duty[8]            = {0};

#include "esp_pm.h"
esp_err_t       g_stub_esp_pm_configure_err   = 0;
esp_pm_config_t g_stub_esp_pm_last_cfg        = {0};
int             g_stub_esp_pm_configure_calls = 0;

int g_stub_sem_create_fail = 0;

int64_t g_stub_esp_timer_us = 0;

int g_stub_esp_restart_calls = 0;
void esp_restart(void) { g_stub_esp_restart_calls++; }
