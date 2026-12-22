/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_ENGINE_CAPTURE_H_
#define HN_ENGINE_CAPTURE_H_

#include <stdint.h>

#include "transport/protocol.h"

void hn_capture_init(void);

/* PIO_IN_CFG request payload. Returns status and the actual sample rate. */
hn_status_t hn_capture_cfg(const uint8_t *payload, uint16_t len, uint32_t *actual_rate);

/* PIO_IN_CTRL(action). */
hn_status_t hn_capture_ctrl(uint8_t action);

/* Main-loop pump: DMA ring -> capture ring -> STREAM_SAMPLE frames. */
void hn_capture_task(void);

/* Capture buffer occupancy in bytes (GET_STATUS.cap_buffer_used). */
uint32_t hn_capture_buffer_used(void);

/* Disconnect / RESET: stop acquisition and clear session state. */
void hn_capture_reset(void);

#endif /* HN_ENGINE_CAPTURE_H_ */
