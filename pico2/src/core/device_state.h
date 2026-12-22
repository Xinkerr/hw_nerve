/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_DEVICE_STATE_H_
#define HN_DEVICE_STATE_H_

#include <stdbool.h>
#include <stdint.h>

#include "transport/protocol.h"

#define HN_TOTAL_PIO_SM 12u

/* Central device state shared by transport and engines.
 * Kept intentionally small for now; will grow as engines are added. */
typedef struct {
    bool armed;                 /* OUT_ARM(enable=1) */
    bool capture_running;       /* PIO input capture streaming */
    bool playback_running;      /* PIO output playing */
    uint32_t claimed_mask;      /* pins enabled via SET_PIN */
    uint16_t last_error;        /* last non-OK status code */
    uint16_t sm_used;           /* PIO state machines allocated */
    uint32_t capture_buffer_used;
} hn_device_state_t;

extern hn_device_state_t g_hn_device;

void hn_device_init(void);

/* Disconnect / RESET safety: stop sessions, unarm, release pins, all Hi-Z.
 * Engines must hook their stop paths here once implemented. */
void hn_device_safe_stop(void);

void hn_device_set_last_error(hn_status_t err);
uint16_t hn_device_last_error(void);
uint32_t hn_device_free_pio_sm(void);
uint8_t hn_device_status_flags(void);

#endif /* HN_DEVICE_STATE_H_ */
