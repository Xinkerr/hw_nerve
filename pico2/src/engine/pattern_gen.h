/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_ENGINE_PATTERN_GEN_H_
#define HN_ENGINE_PATTERN_GEN_H_

#include <stdint.h>

#include "transport/protocol.h"

void hn_pio_out_init(void);

/* PIO_OUT_CFG request payload (without frame header). */
hn_status_t hn_pio_out_cfg(const uint8_t *payload, uint16_t len);

/* PIO_OUT_DATA request payload (arrives on endpoint 0x02). */
hn_status_t hn_pio_out_data(const uint8_t *payload, uint16_t len);

/* PIO_OUT_CTRL(action). */
hn_status_t hn_pio_out_ctrl(uint8_t action);

/* Main-loop poll for natural playback completion. */
void hn_pio_out_task(void);

/* OUT_ARM(enable=0): stop driving immediately, pins back to Hi-Z. */
void hn_pio_out_disarm(void);

/* Disconnect / RESET: stop playback and clear session configuration. */
void hn_pio_out_reset(void);

#endif /* HN_ENGINE_PATTERN_GEN_H_ */
