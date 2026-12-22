/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 Xinkerr
 */
#ifndef HN_ENGINE_UART_BRIDGE_H_
#define HN_ENGINE_UART_BRIDGE_H_

#include <stdbool.h>
#include <stdint.h>

#include "transport/protocol.h"

void hn_uart_init(void);

hn_status_t hn_uart_cfg(uint8_t port, uint8_t data_bits, uint8_t parity,
                        uint8_t stop_bits, uint32_t baud, uint32_t *actual_baud);

hn_status_t hn_uart_ctrl(uint8_t port, bool enable);

/* Main-loop pump: bridge CDC <-> hardware UART FIFOs. */
void hn_uart_task(void);

/* Safe stop / RESET: disable both ports and restore default line coding. */
void hn_uart_reset(void);

#endif /* HN_ENGINE_UART_BRIDGE_H_ */
